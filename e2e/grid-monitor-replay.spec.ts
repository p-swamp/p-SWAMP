import { test, expect, type Page } from '@playwright/test'

import { choose } from './helpers'

/**
 * The grid monitor's player: one browser switches its monitor to the remote
 * history and back, while another stays on the live grid.
 *
 * Needs a remote source in GRID_MONITOR_SOURCES: compose sets one, over the
 * remote data stub's synthetic history (a year from 2025-10-01 at 50 Hz). On a
 * server without one the spec is skipped.
 */

const bar = (page: Page) => page.getByRole('region', { name: 'Player' })
const source = (page: Page) => bar(page).getByRole('group', { name: 'Source' })
const cursor = (page: Page) => bar(page).getByTestId('player-cursor')
const status = (page: Page) => page.getByRole('region', { name: 'Status' })
const frequencyFooter = (page: Page) => page.getByRole('region', { name: 'Frequency' }).locator('footer')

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

    // A history lands paused at its start, with its timeline.
    await switchTo(page, 'remote')
    await expect(bar(page).getByText(/^Recorded · Paused$/)).toBeVisible()
    await expect(bar(page).getByTestId('coverage-readout')).toHaveText(
      'Coverage 2025-10-01 00:00:00 → 2026-10-01 00:00:00 UTC · 365 d',
    )
    await expect(cursor(page)).toHaveText('2025-10-01 00:00:00.000 UTC')

    // Moved and played, the docks read the replay: its stations' frequencies,
    // and the Status panel says which history.
    await bar(page).getByLabel('Jump to (UTC)').fill('2025-10-02 00:00')
    await bar(page).getByRole('button', { name: 'Go', exact: true }).click()
    await expect(cursor(page)).toHaveText('2025-10-02 00:00:00.000 UTC')
    await choose(page, 'Speed', '5×')
    await bar(page).getByRole('button', { name: 'Play', exact: true }).click()
    await expect(bar(page).getByText(/^Recorded · Playing$/)).toBeVisible()
    await expect(cursor(page)).not.toHaveText('2025-10-02 00:00:00.000 UTC')
    await expect(status(page).getByText(/Replay \(remote\) · \d+ channels @ 50 Hz/)).toBeVisible({ timeout: 30_000 })
    await expect(frequencyFooter(page)).toHaveText(/^\d+ stations · f \[Hz\]$/)
    await expect(frequencyFooter(page)).not.toHaveText(live!)
    // Its stations are none of the grid's: the grid view says so in place of the map.
    await expect(page.getByTestId('grid-view-off-grid')).toBeVisible()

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

    // Back on the live grid.
    await page.goto('/')
    await switchTo(page, 'rtsim')
    await expect(bar(page).getByText('LIVE', { exact: true })).toBeVisible()
    await expect(cursor(page)).toHaveCount(0)
    await expect(status(page).getByText(/Live simulation \(rtsim\)/)).toBeVisible({ timeout: 30_000 })
    await expect(frequencyFooter(page)).toHaveText(live!, { timeout: 30_000 })
    await expect(page.getByTestId('grid-view-off-grid')).toHaveCount(0)
  })
})
