import { test, expect, type Page } from '@playwright/test'

import { choose } from './helpers'

/**
 * The grid monitor's player: one browser switches its monitor to the remote
 * history and back, while another stays on the live grid.
 *
 * Needs a remote source in GRID_MONITOR_SOURCES: compose sets one, over the
 * remote data stub's synthetic history (a year from 2025-10-01 at 50 Hz). On a
 * server without one the spec is skipped. The stub's stations are Nordic44's, the
 * default grid: a replay of it is on the map there, and off it on the sample grid
 * (CI's).
 */

const bar = (page: Page) => page.getByRole('region', { name: 'Player' })
const source = (page: Page) => bar(page).getByRole('group', { name: 'Source' })
const cursor = (page: Page) => bar(page).getByTestId('player-cursor')
const status = (page: Page) => page.getByRole('region', { name: 'Status' })
const frequencyFooter = (page: Page) => page.getByRole('region', { name: 'Frequency' }).locator('footer')
const typedTime = (page: Page) => bar(page).getByLabel('Date and time shown (UTC)')

/** Moves the replay's playhead by typing a time (UTC, as the player writes it). */
async function seekTo(page: Page, utc: string) {
  await typedTime(page).fill(utc)
  await typedTime(page).press('Enter')
}

/** A cold server's run waits for the CIM graph and the simulation to start. */
const COLD_START_MS = 120_000

async function openLive(page: Page, path = '/') {
  await page.goto(path)
  await expect(source(page).getByRole('button', { name: 'rtsim', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
    { timeout: COLD_START_MS },
  )
  await expect(bar(page).getByText('LIVE', { exact: true })).toBeVisible()
}

/** Whether the grid the server loaded has the stub's stations (its `OSLO_300`, say). */
async function replayIsOnTheGrid(page: Page): Promise<boolean> {
  const model = (await (await page.request.get('/api/grid/model')).json()) as { buses: { name: string }[] }
  return model.buses.some((bus) => bus.name === 'OSLO_300')
}

async function switchTo(page: Page, name: string) {
  await source(page).getByRole('button', { name, exact: true }).click()
  await expect(source(page).getByRole('button', { name, exact: true })).toHaveAttribute('aria-pressed', 'true')
}

test.describe('grid monitor replay', () => {
  test('a browser replays the remote history while another stays on the live grid', async ({ page, browser }) => {
    test.setTimeout(COLD_START_MS + 90_000)
    await openLive(page)
    test.skip((await source(page).getByRole('button', { name: 'remote', exact: true }).count()) === 0, 'no remote source configured')
    await expect(frequencyFooter(page)).toHaveText(/^\d+ stations · f \[Hz\]$/, { timeout: 60_000 })
    const live = await frequencyFooter(page).textContent()
    const onTheGrid = await replayIsOnTheGrid(page)

    // A history lands paused at its start, with the navigator over it: the time typed in UTC, and
    // the slider. Its band is read from the history, which the remote one cannot thin yet: that
    // 15 minutes are too long to read for, it says.
    await switchTo(page, 'remote')
    await expect(bar(page).getByText(/^Recorded · Paused$/)).toBeVisible()
    await expect(cursor(page)).toHaveText('2025-10-01 00:00:00.000 UTC')
    await expect(typedTime(page)).toHaveValue('2025-10-01T00:00') // a browser leaves out whole seconds
    await expect(bar(page).getByRole('button', { name: '15 min around the time shown' })).toHaveAttribute('aria-pressed', 'true')
    await expect(bar(page).getByRole('button', { name: 'Everything recorded' })).toBeVisible()
    await expect(bar(page).getByText(/^Too long to draw: remote reads every frame/)).toBeVisible({ timeout: 30_000 })

    // Moved and played, the docks read the replay: its stations' frequencies,
    // and the Status panel says which history.
    await seekTo(page, '2025-10-02T00:00')
    await expect(cursor(page)).toHaveText('2025-10-02 00:00:00.000 UTC')
    await bar(page).getByRole('button', { name: '10 s forward' }).click()
    await expect(cursor(page)).toHaveText('2025-10-02 00:00:10.000 UTC')
    await choose(page, 'Speed', '5×')
    await bar(page).getByRole('button', { name: 'Play', exact: true }).click()
    await expect(bar(page).getByText(/^Recorded · Playing$/)).toBeVisible()
    await expect(cursor(page)).not.toHaveText('2025-10-02 00:00:10.000 UTC')
    await expect(status(page).getByText(/Replay \(remote\) · \d+ channels @ 50 Hz/)).toBeVisible({ timeout: 30_000 })
    await expect(frequencyFooter(page)).toHaveText(/^\d+ stations · f \[Hz\]$/)
    const layers = page.getByRole('region', { name: 'Grid view' }).getByRole('button', { name: 'Layers' })
    if (onTheGrid) {
      // Its stations are the grid's, so the map stays.
      await expect(page.getByTestId('grid-view-off-grid')).toHaveCount(0)
      await expect(layers).toBeVisible()
    } else {
      // Its stations are none of the grid's: the grid view says so in place of the map,
      // whose controls go with it.
      await expect(frequencyFooter(page)).not.toHaveText(live!)
      await expect(page.getByTestId('grid-view-off-grid')).toBeVisible()
      await expect(layers).toHaveCount(0)
    }
    // The docks are in the player's time: UTC, with the date.
    await expect(status(page).getByRole('columnheader', { name: 'Time stamp (UTC)' })).toBeVisible()
    await expect(status(page).getByRole('cell', { name: /^2025-10-02 \d\d:\d\d:\d\d$/ }).first()).toBeVisible({ timeout: 30_000 })

    // Another browser (a context of its own, so another client id) is on the live grid.
    const other = await browser.newContext()
    try {
      const theirs = await other.newPage()
      await openLive(theirs)
      await expect(status(theirs).getByText(/Live simulation \(rtsim\)/)).toBeVisible({ timeout: 30_000 })
      await expect(frequencyFooter(theirs)).toHaveText(live!, { timeout: 30_000 })
    } finally {
      await other.close()
    }

    await bar(page).getByRole('button', { name: 'Pause', exact: true }).click()
    await expect(bar(page).getByText(/^Recorded · Paused$/)).toBeVisible()

    // A focused route holds the same run, so the replay goes on there. (Its
    // panel is a page of its own, not a named dock.)
    await page.goto('/app-status')
    await expect(bar(page).getByText(/^Recorded · Paused$/)).toBeVisible({ timeout: 30_000 })
    await expect(page.getByText(/Replay \(remote\) · \d+ channels/)).toBeVisible({ timeout: 30_000 })

    // The islanding detection page reads the same run: it says it shows a
    // replay, and can leave it, which the monitor then has too.
    await page.goto('/islanding-detection')
    const picker = page.getByRole('group', { name: 'Source' })
    await expect(page.getByText(/^Recorded · Paused$/)).toBeVisible({ timeout: 30_000 })
    await expect(page.getByTestId('player-cursor')).toHaveText(/^2025-10-02 .* UTC$/)
    await picker.getByRole('button', { name: 'rtsim', exact: true }).click()
    await expect(page.getByText('LIVE', { exact: true })).toBeVisible()
    await expect(page.getByTestId('player-cursor')).toHaveCount(0)

    // Back on a history, and from there on the live grid.
    await page.goto('/')
    await switchTo(page, 'remote')
    await expect(bar(page).getByText(/^Recorded · Paused$/)).toBeVisible()
    await switchTo(page, 'rtsim')
    await expect(bar(page).getByText('LIVE', { exact: true })).toBeVisible()
    await expect(cursor(page)).toHaveCount(0)
    await expect(status(page).getByText(/Live simulation \(rtsim\)/)).toBeVisible({ timeout: 30_000 })
    await expect(frequencyFooter(page)).toHaveText(live!, { timeout: 30_000 })
    await expect(page.getByTestId('grid-view-off-grid')).toHaveCount(0)
    await expect(layers).toBeVisible()
    await expect(status(page).getByRole('columnheader', { name: 'Time stamp', exact: true })).toBeVisible()
  })

  test('a move of the replay leaves no module status, and no verdict, from before it', async ({ page }) => {
    test.setTimeout(COLD_START_MS + 90_000)
    await openLive(page)
    test.skip((await source(page).getByRole('button', { name: 'remote', exact: true }).count()) === 0, 'no remote source configured')
    await switchTo(page, 'remote')
    await seekTo(page, '2025-10-02T00:00')
    await choose(page, 'Speed', '5×')
    await bar(page).getByRole('button', { name: 'Play', exact: true }).click()
    const row = status(page).getByRole('row', { name: /islanding-detection/ })
    await expect(row).toContainText('2025-10-02', { timeout: 30_000 }) // the replay's row, not the live grid's
    await bar(page).getByRole('button', { name: 'Pause', exact: true }).click()
    await expect(bar(page).getByText(/^Recorded · Paused$/)).toBeVisible()
    // Paused, its modules have nothing to say; what they said last still holds.
    await page.waitForTimeout(4000)
    await expect(row).not.toContainText('(stale)')

    await seekTo(page, '2025-10-03T00:00')
    await expect(cursor(page)).toHaveText('2025-10-03 00:00:00.000 UTC')
    await expect(row).toHaveCount(0)
    await switchTo(page, 'rtsim')
  })

  test('a switch of source closes the alarm that was open', async ({ page }) => {
    test.setTimeout(COLD_START_MS + 60_000)
    await openLive(page, '/islanding?alarm=of-the-live-grid')
    test.skip((await source(page).getByRole('button', { name: 'remote', exact: true }).count()) === 0, 'no remote source configured')
    await expect(page).toHaveURL(/alarm=/) // a page that has just opened keeps it
    await switchTo(page, 'remote')
    await expect(page).toHaveURL(/\/islanding$/)
    // Nothing has assessed the history yet: that must not read as all clear.
    const islands = page.getByRole('region', { name: 'Islands' })
    await expect(islands.getByText('Not assessed', { exact: true })).toBeVisible()
    await expect(page.getByText('Intact', { exact: true })).toHaveCount(0)
    await switchTo(page, 'rtsim')
  })

  test('a browser the server has no run for is told so, and still shows the live grid', async ({ page }) => {
    test.setTimeout(COLD_START_MS + 60_000)
    await page.routeWebSocket(/\/api\/player\/ws/, (ws) => ws.close({ code: 1013 }))
    await page.goto('/')
    await expect(bar(page).getByTestId('player-offline')).toContainText('The server is at capacity')
    await expect(bar(page).getByTestId('player-offline')).toContainText('shows the live grid and cannot replay')
    await expect(status(page).getByText(/Live simulation \(rtsim\)/)).toBeVisible({ timeout: COLD_START_MS })
    await expect(frequencyFooter(page)).toHaveText(/^\d+ stations · f \[Hz\]$/, { timeout: 60_000 })
  })
})
