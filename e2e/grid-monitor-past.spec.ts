import { test, expect, type APIRequestContext, type Page } from '@playwright/test'

import { islandGamma, resetGrid } from './helpers'

/**
 * The grid monitor at a past time (ADR-019; `doc/WIP-adr-019-plan.md`, step 5):
 * `?time=past&at=…` in the URL, the shell's time bar with its steps and its
 * slider, the docks reading the recording, and an open alarm's traces, which
 * run from a minute before the alarm, recorded then live.
 *
 * Needs a recorder of the live grid's frames named `frames`, which only
 * `docker-compose.recording.yml` adds. `E2E_RECORDING=1` has the stack
 * Playwright starts take it (`playwright.config.ts`), as CI's e2e job does:
 *
 *   E2E_RECORDING=1 uv run pswamp test playwright
 *
 * Without one (`GET /api/time-window/history` answers 404) every test here is
 * skipped. The alarm's test splits the sample grid, as
 * `grid-monitor.spec.ts` does, and is skipped on another grid.
 */
test.describe.configure({ mode: 'serial' })

/** A client id for the commands this spec sends itself (digits, as every id is). */
const SPEC_CLIENT = '990002'
/** A cold server's monitor waits for the CIM graph and the simulation to start. */
const COLD_START_MS = 120_000
/** How far before now the tests' playhead sits: the recorder writes about once a second. */
const BEHIND_S = 10

/** The player's bar, which at a past time shows the instant, its steps and the slider. */
const timeBar = (page: Page) => page.getByRole('region', { name: 'Player' })
/** The bar's way back to live: there only at a past time. */
const backToLive = (page: Page) => timeBar(page).getByRole('button', { name: 'Back to live' })
const slider = (page: Page) => timeBar(page).getByRole('slider', { name: 'Time shown' })
const frequency = (page: Page) => page.getByRole('region', { name: 'Frequency' })

const iso = (seconds: number) => new Date(seconds * 1000).toISOString()

/** The playhead in the page's URL, in epoch seconds; `null` when the time is live. */
function playhead(page: Page): number | null {
  const at = new URL(page.url()).searchParams.get('at')
  return at === null ? null : Date.parse(at) / 1000
}

/** Seconds now, whole: the URL keeps milliseconds, and a whole second compares exactly. */
const now = () => Math.floor(Date.now() / 1000)

/** The first frequency channel's key, once the live grid streams. */
async function frequencyKey(request: APIRequestContext): Promise<string> {
  // A cold stack refuses connections at first: that is "not yet", not a failure.
  const status = () => request.get('/api/time-window/channels').then((answer) => answer.status(), () => 0)
  await expect.poll(status, { timeout: COLD_START_MS }).toBe(200)
  const { channels } = (await (await request.get('/api/time-window/channels')).json()) as {
    channels: { key: string; measurement: string }[]
  }
  const key = channels.find((channel) => channel.measurement === 'f')?.key
  expect(key, 'the live grid has a frequency channel').toBeTruthy()
  return key!
}

/** The recorded times of `key` over the last `seconds`; `null` when the server records no frames. */
async function recordedTimes(request: APIRequestContext, key: string, seconds: number): Promise<number[] | null> {
  const end = Date.now() / 1000
  const query = new URLSearchParams({ start: iso(end - seconds), end: iso(end), points: String(seconds), channels: key })
  const answer = await request.get(`/api/time-window/history?${query}`)
  if (answer.status() === 404) return null
  expect(answer.ok(), `history: ${answer.status()}`).toBe(true)
  return ((await answer.json()) as { t: (number | null)[] }).t.filter((t): t is number => t !== null)
}

test.describe('Grid monitor at a past time', () => {
  test.beforeAll(async ({ request }) => {
    test.setTimeout(COLD_START_MS + 120_000)
    const key = await frequencyKey(request)
    test.skip((await recordedTimes(request, key, 60)) === null, 'the server records no frames (docker-compose.recording.yml)')
    // A just-started stack: wait until the recording holds a whole window before the tests' playhead.
    const recordedFor = async () => {
      const first = (await recordedTimes(request, key, 60))?.[0]
      return first === undefined ? 0 : Date.now() / 1000 - first
    }
    await expect.poll(recordedFor, { timeout: 90_000 }).toBeGreaterThan(BEHIND_S + 30)
  })

  test('a past time in the URL shows the recording, and the time bar steps it and goes back to live', async ({ page }) => {
    const at = now() - BEHIND_S
    await page.goto(`/?time=past&at=${iso(at)}`)
    await expect(backToLive(page)).toBeVisible()
    await expect(timeBar(page).getByText('Recorded', { exact: true })).toBeVisible()
    await expect(timeBar(page).getByText('the alarm list and the module statuses stay live')).toBeVisible()

    // The frequency dock reads the thirty seconds to the playhead from the recording.
    await expect(frequency(page).getByText('Recorded', { exact: true })).toBeVisible()
    await expect(frequency(page).locator('footer')).toHaveText(/^\d+ stations · f \[Hz\]$/, { timeout: 30_000 })

    await timeBar(page).getByRole('button', { name: '10 s back' }).click()
    await expect.poll(() => playhead(page)).toBe(at - 10)
    await expect(frequency(page).locator('footer')).toHaveText(/^\d+ stations · f \[Hz\]$/)
    await timeBar(page).getByRole('button', { name: '10 s forward' }).click()
    await expect.poll(() => playhead(page)).toBe(at)

    await backToLive(page).click()
    await expect.poll(() => playhead(page)).toBeNull()
    await expect(page).not.toHaveURL(/time=/)
    await expect(backToLive(page)).toHaveCount(0)
    await expect(timeBar(page).getByText('LIVE', { exact: true })).toBeVisible()
    await expect(frequency(page).getByText('Recorded', { exact: true })).toHaveCount(0)
  })

  test('the player does not offer the recording of the live grid', async ({ page }) => {
    // `frames` is read for the past, beside the recorded results; replayed, its modules would
    // say what need not match them (FRAMES_PLAYER=false).
    await page.goto('/')
    const sources = timeBar(page).getByRole('group', { name: 'Source' })
    await expect(sources.getByRole('button', { name: 'rtsim', exact: true })).toHaveAttribute('aria-pressed', 'true', {
      timeout: COLD_START_MS,
    })
    await expect(sources.getByRole('button', { name: 'frames', exact: true })).toHaveCount(0)
  })

  test('the slider draws the recorded band and moves the playhead when let go', async ({ page }) => {
    const at = now() - BEHIND_S
    await page.goto(`/?time=past&at=${iso(at)}`)
    await expect(slider(page)).toHaveValue(String(at))
    // With no alarm open, its span is fifteen minutes around the playhead, cut short by now and
    // keeping its width, so most of it is before the playhead.
    await expect(timeBar(page).getByRole('button', { name: '15 min around the time shown' })).toHaveAttribute('aria-pressed', 'true')
    const min = Number(await slider(page).getAttribute('min'))
    expect(at - min).toBeGreaterThan(600)
    expect(at - min).toBeLessThanOrEqual(900)
    // The band of every station's frequency, one thinned read of the recording.
    await expect(timeBar(page).getByTestId('time-slider-band')).toBeAttached({ timeout: 30_000 })
    await expect(timeBar(page).getByText('Nothing recorded in this span')).toHaveCount(0)
    await expect(timeBar(page).getByText('Reading the overview…')).toHaveCount(0)

    // The keyboard: a step of a second, committed as the key comes up.
    await slider(page).focus()
    await page.keyboard.press('ArrowLeft')
    await expect.poll(() => playhead(page)).toBe(at - 1)
    await expect(slider(page)).toHaveValue(String(at - 1))

    // The pointer: a click a fifth of the way along, committed as it is let go. Where it lands may
    // be before this stack recorded anything, so what is checked is that the docks read it.
    const windowsRead: number[] = []
    page.on('response', (answer) => {
      const url = new URL(answer.url())
      if (url.pathname.endsWith('/api/time-window/history') && answer.ok()) {
        windowsRead.push(Date.parse(url.searchParams.get('end')!) / 1000)
      }
    })
    const box = (await slider(page).boundingBox())!
    await page.mouse.click(box.x + box.width / 5, box.y + box.height / 2)
    await expect.poll(() => playhead(page)).toBeLessThan(at - 300)
    const moved = playhead(page)!
    expect(moved).toBeGreaterThanOrEqual(min)
    await expect(slider(page)).toHaveValue(String(moved))
    // The span stays put while the playhead is in it (but for growing with now, every 10 s, at its
    // width), and the measurement window follows the playhead.
    expect(Number(await slider(page).getAttribute('min')) - min).toBeLessThanOrEqual(11)
    await expect.poll(() => windowsRead.includes(moved), { timeout: 30_000 }).toBe(true)
  })

  test('the islanding dashboard and the phasors read the recording at a past time', async ({ page }) => {
    const at = now() - BEHIND_S
    const pastOf = (panel: string) =>
      page.waitForResponse((answer) => new URL(answer.url()).pathname.endsWith(`/api/${panel}/past`))

    const islandingPast = pastOf('islanding')
    await page.goto(`/islanding?time=past&at=${iso(at)}`)
    expect((await islandingPast).status()).toBe(200)
    await expect(backToLive(page)).toBeVisible()
    const islands = page.getByRole('region', { name: 'Islands' })
    await expect(islands.getByRole('cell', { name: 'System', exact: true })).toBeVisible({ timeout: 30_000 })
    await expect(islands.getByText(/Nothing recorded to show/)).toHaveCount(0)

    // A focused route's bar says it is a past time, with no slider (it has no alarm to span).
    const phasorsPast = pastOf('phasors')
    await page.goto(`/phasors?time=past&at=${iso(at)}`)
    expect((await phasorsPast).status()).toBe(200)
    await expect(backToLive(page)).toBeVisible()
    await expect(slider(page)).toHaveCount(0)
    await expect(page.getByText(/^max [\d.]+ kV · mean angle/)).toBeVisible({ timeout: 30_000 })
    await expect(page.getByText(/Nothing recorded to show/)).toHaveCount(0)
  })

  test("an open alarm's traces run from the recording, and Show details puts the playhead in it", async ({ page }) => {
    // The detector needs its 10 s window after the split, so this waits for real time to pass.
    test.setTimeout(150_000)
    await page.goto('/')
    await islandGamma(page, SPEC_CLIENT)
    try {
      await expect(page.getByRole('region', { name: 'Grid view' }).getByText(/\d+ islands?/)).toBeVisible({ timeout: 90_000 })
      const alarm = page
        .getByRole('region', { name: 'Alarms' })
        .getByRole('row', { name: /islanding-detection/ })
        .first()
      await alarm.click()
      await expect(page).toHaveURL(/\/islanding\?alarm=[\w-]+$/)

      // Live, the alarm's chart starts a minute before it: recorded, then the live window.
      const details = page.getByRole('region', { name: 'Alarm details' })
      await expect(details.getByText('From a minute before the alarm: recorded, then live.')).toBeVisible({ timeout: 30_000 })
      await expect(backToLive(page)).toHaveCount(0)

      // Show details: the playhead twenty seconds after the alarm's start, but never past now (the
      // alarm was raised moments ago), the alarm still open, and the slider over the alarm's span,
      // from a minute before it.
      const clicked = Date.now() / 1000
      await details.getByRole('button', { name: 'Show details' }).click()
      await expect(page).toHaveURL(/time=past/)
      await expect(page).toHaveURL(/alarm=[\w-]+/)
      const at = playhead(page)!
      expect(at).toBeLessThanOrEqual(clicked)
      await expect(slider(page)).toBeVisible()
      expect(Number(await slider(page).inputValue())).toBeCloseTo(at, 0)
      // The alarm's start, to the whole second below it (the slider's edges are whole seconds).
      const start = Number(await slider(page).getAttribute('min')) + 60
      expect(at).toBeGreaterThan(start - 1) // the playhead is a whole second
      expect(at).toBeLessThan(start + 21)
      await expect(timeBar(page).getByTestId('time-slider-band')).toBeAttached({ timeout: 30_000 })
      // At a past time the chart is the playhead's window, not the alarm's growing one.
      await expect(details.getByText(/From a minute before the alarm/)).toHaveCount(0)
      await expect(details.getByRole('button', { name: 'Whole alarm' })).toBeVisible()

      // The alarm is a mark on the slider's band (the newest is this one), and opens at its start.
      const mark = timeBar(page).getByRole('button', { name: /^islanding-detection alarm at / }).last()
      await expect(mark).toBeVisible()
      await mark.click()
      await expect(page).toHaveURL(/\/islanding\?time=past&at=[^&]+&alarm=[\w-]+$/)
      // Twenty seconds after the alarm's start; `start` is the slider's edge, a whole second below it.
      await expect.poll(() => playhead(page)).toBeGreaterThanOrEqual(start + 20)
      expect(playhead(page)!).toBeLessThan(start + 21)
      await backToLive(page).click()
      await expect(page).toHaveURL(/\/islanding\?alarm=[\w-]+$/)
    } finally {
      await resetGrid(page, SPEC_CLIENT)
    }
  })
})
