import { test, expect, type Page } from '@playwright/test'
import type { Wire } from '../app/client-web/src/api/wire'

import { islandGamma as splitGamma, resetGrid as reset } from './helpers'

// The grid monitor shows the live grid: one simulation of the grid in the CIM
// graph, and one alarm list, for every client. Some tests split the grid on the
// CIM graph (which every visitor shares) and put it back afterwards, so they run
// one after the other.
test.describe.configure({ mode: 'serial' })

/** A client id for the commands this spec sends itself (digits, as every id is). */
const SPEC_CLIENT = '990001'

const islandGamma = (page: Page) => splitGamma(page, SPEC_CLIENT)
const resetGrid = (page: Page) => reset(page, SPEC_CLIENT)

/** The shell's docks, on every dashboard. */
const DOCKS = [
    'Grid view',
    'Frequency',
    'Status',
    'Alarms',
]

const gridCanvas = (page: Page) =>
    page.getByRole('img', { name: 'The grid in the CIM graph' })

/**
 * What the grid view is showing, as counts of its pixels. What a canvas shows
 * cannot be asked of the DOM, so the pixels are read and sorted:
 *
 * - `lit` is anything that is not background. The plot background is a dark
 *   teal whose red channel is 30; everything drawn over it is far brighter.
 * - `red` and `blue` are what a heat map tints the map, once its quantity is well
 *   off the middle of its scale: red where it is low, blue where it is high.
 *   Nothing else on the view is a red or a blue this pure, apart from the few
 *   pixels of a dead branch.
 *
 * The view is a WebGL canvas, which has no `getImageData` of its own, so it is
 * copied onto a 2D one and read there.
 */
async function countPixels(page: Page): Promise<{ lit: number; red: number; blue: number }> {
    return gridCanvas(page).evaluate((canvas: HTMLCanvasElement) => {
        const copy = document.createElement('canvas')
        copy.width = canvas.width
        copy.height = canvas.height
        const ctx = copy.getContext('2d')!
        ctx.drawImage(canvas, 0, 0)
        const { data } = ctx.getImageData(0, 0, copy.width, copy.height)
        const counts = { lit: 0, red: 0, blue: 0 }
        for (let i = 0; i < data.length; i += 4) {
            const [r, g, b] = [data[i], data[i + 1], data[i + 2]]
            if (r > 90) counts.lit++
            if (r > 90 && g < 60 && b < 70) counts.red++
            if (b > 150 && r < 90 && g < 90) counts.blue++
        }
        return counts
    })
}

const litPixels = async (page: Page) => (await countPixels(page)).lit
const tintedPixels = async (page: Page, tint: 'red' | 'blue') =>
    (await countPixels(page))[tint]

test.describe('Grid monitor', () => {
    test.afterEach(async ({ page }) => resetGrid(page))

    test('opens as a main window: the grid view and its docks', async ({ page }) => {
        await page.goto('/')
        for (const dock of DOCKS) {
            await expect(page.getByRole('region', { name: dock })).toBeVisible()
        }
        // With no dashboard and no alarm open, the map has the window.
        await expect(page.getByRole('region', { name: 'Line outages' })).toHaveCount(0)
        await expect(page.getByRole('button', { name: 'Dashboard beside the map' })).toHaveCount(0)
        // A window, not a document: nothing on it is reached by scrolling the page.
        const overflow = await page.evaluate(
            () => document.documentElement.scrollHeight - window.innerHeight,
        )
        expect(overflow).toBeLessThanOrEqual(0)
    })

    test('opens six sockets, one per stream, however many views read them', async ({ page }) => {
        // Only the monitor's: under the Vite dev server the page also holds a
        // hot-reload socket, and every page holds the error tray's.
        const sockets: string[] = []
        page.on('websocket', (ws) => {
            const { pathname } = new URL(ws.url())
            if (pathname.includes('/api/') && !pathname.endsWith('/api/errors/ws')) sockets.push(pathname)
        })
        await page.goto('/')
        await expect(page.getByRole('region', { name: 'Status' }).getByRole('row', { name: /islanding-detection/ })).toBeVisible({ timeout: 60_000 })
        await expect.poll(() => [...sockets].sort()).toEqual([
            '/api/app-status/ws',
            '/api/islanding/ws',
            '/api/line-outage/ws',
            '/api/phasors/ws',
            '/api/player/ws',
            '/api/time-window/ws',
        ])
    })

    test('draws the grid, in 3D and in 2D', async ({ page }) => {
        await page.goto('/')
        const view = page.getByRole('region', { name: 'Grid view' })

        await expect(view.getByRole('button', { name: '3d', exact: true })).toHaveAttribute('aria-pressed', 'true')
        await expect.poll(() => litPixels(page)).toBeGreaterThan(1000)

        await view.getByRole('button', { name: '2d', exact: true }).click()
        await expect(view.getByRole('button', { name: '2d', exact: true })).toHaveAttribute('aria-pressed', 'true')
        await expect.poll(() => litPixels(page)).toBeGreaterThan(1000)
    })

    test('the camera and the 2D/3D choice survive a reload', async ({ page }) => {
        await page.goto('/')
        const view = page.getByRole('region', { name: 'Grid view' })
        await expect.poll(() => litPixels(page)).toBeGreaterThan(1000)

        await view.getByRole('button', { name: '2d', exact: true }).click()
        await gridCanvas(page).hover()
        await page.mouse.wheel(0, -400)
        // Saved once the scrolling stops, not on every step of it.
        await expect
            .poll(() => page.evaluate(() => JSON.parse(sessionStorage.getItem('pswamp.gridView.camera') ?? '{}').camera2D))
            .toBeTruthy()
        const zoomed = await page.evaluate(() => JSON.parse(sessionStorage.getItem('pswamp.gridView.camera')!).camera2D.scale)

        await page.reload()
        await expect(view.getByRole('button', { name: '2d', exact: true })).toHaveAttribute('aria-pressed', 'true')
        await expect.poll(() => litPixels(page)).toBeGreaterThan(1000)
        // Restored, not refitted: the reset view would be saved as no camera.
        expect(await page.evaluate(() => JSON.parse(sessionStorage.getItem('pswamp.gridView.camera')!).camera2D.scale)).toBe(zoomed)

        await view.getByRole('button', { name: 'Reset view' }).click()
        await expect
            .poll(() => page.evaluate(() => JSON.parse(sessionStorage.getItem('pswamp.gridView.camera') ?? '{}').camera2D))
            .toBeNull()
    })

    for (const layer of ['Lines', 'Countries']) {
        test(`${layer} can be switched off and on`, async ({ page }) => {
            await page.goto('/')
            const view = page.getByRole('region', { name: 'Grid view' })
            await expect.poll(() => litPixels(page)).toBeGreaterThan(1000)
            if (layer === 'Countries') {
                const response = await page.request.get('/api/grid/model')
                expect(response.ok(), `Grid model returned ${response.status()}`).toBeTruthy()
                const model: Wire['GridModel'] = await response.json()
                test.skip(!model.diagram?.outlines.length, 'the grid has no country outlines')
            }
            await view.getByRole('button', { name: 'Layers' }).click()
            await view.getByRole('checkbox', { name: 'Buses', exact: true }).uncheck()
            const otherLayer = layer === 'Lines' ? 'Countries' : 'Lines'
            await view.getByRole('checkbox', { name: otherLayer, exact: true }).uncheck()
            await expect.poll(() => litPixels(page)).toBeGreaterThan(0)

            await view.getByRole('checkbox', { name: layer, exact: true }).uncheck()
            await expect.poll(() => litPixels(page)).toBe(0)

            await view.getByRole('checkbox', { name: layer, exact: true }).check()
            await expect.poll(() => litPixels(page)).toBeGreaterThan(0)
        })
    }

    test('the voltage heat map can be spread over the grid, flat and as a surface', async ({ page }) => {
        // A healthy grid sits within a few percent of nominal, the middle of the
        // scale, so there is no tint to count: this checks the layer and its scale.
        await page.goto('/')
        const view = page.getByRole('region', { name: 'Grid view' })
        await expect.poll(() => litPixels(page)).toBeGreaterThan(1000)

        await view.getByRole('button', { name: 'Layers' }).click()
        await view.getByRole('radio', { name: 'Voltage heat map' }).check()
        await expect(view.getByLabel(/Colour scale: voltage/)).toBeVisible()
        await view.getByRole('button', { name: '2d', exact: true }).click()
        await expect(view.getByLabel(/Colour scale: voltage/)).toBeVisible()
        await expect.poll(() => litPixels(page)).toBeGreaterThan(1000)

        await view.getByRole('radio', { name: 'No heat map' }).check()
        await expect(view.getByLabel(/Colour scale: voltage/)).toBeHidden()
    })

    test('the frequency heat map colours an island as it splits off', async ({ page }) => {
        // The detector needs its 10 s window after the split, so this waits for real time to pass.
        test.setTimeout(120_000)
        await page.goto('/')
        const view = page.getByRole('region', { name: 'Grid view' })

        await view.getByRole('button', { name: 'Layers' }).click()
        await view.getByRole('radio', { name: 'Frequency heat map' }).check()
        await expect(view.getByLabel(/Colour scale: frequency/)).toBeVisible()

        // Split apart, the two halves run at frequencies far more than the
        // scale's 35 mHz apart, so one is its blue end and the other its red:
        // as a surface in 3D, and as the flat map in 2D.
        await islandGamma(page)
        await expect(view.getByText(/\d+ islands?/)).toBeVisible({ timeout: 90_000 })
        await expect.poll(() => tintedPixels(page, 'blue')).toBeGreaterThan(200)
        await expect.poll(() => tintedPixels(page, 'red')).toBeGreaterThan(200)

        await view.getByRole('button', { name: '2d', exact: true }).click()
        await expect.poll(() => tintedPixels(page, 'blue')).toBeGreaterThan(200)

        await view.getByRole('radio', { name: 'No heat map' }).check()
        await expect.poll(() => tintedPixels(page, 'blue')).toBeLessThan(200)
    })

    test('lists the modules analysing the live grid in the status dock', async ({ page }) => {
        await page.goto('/')
        const status = page.getByRole('region', { name: 'Status' })
        for (const module of ['islanding-detection', 'line-outage']) {
            await expect(status.getByRole('row', { name: new RegExp(module) })).toBeVisible({ timeout: 60_000 })
        }
        await expect(status.getByText(/Live simulation \(rtsim\)/)).toBeVisible()
    })

    test('an islanding alarm opens on the islanding dashboard, with its details', async ({ page }) => {
        // The detector needs its 10 s window after the split, so this waits for real time to pass.
        test.setTimeout(120_000)
        await page.goto('/')
        await islandGamma(page)

        // Wait for this split to be detected first: the alarm list is everyone's and
        // outlives a test, so an earlier test's alarm may already be listed.
        await expect(page.getByRole('region', { name: 'Grid view' }).getByText(/\d+ islands?/)).toBeVisible({ timeout: 90_000 })
        const alarm = page
            .getByRole('region', { name: 'Alarms' })
            .getByRole('row', { name: /islanding-detection/ })
            .first()
        await expect(alarm).toBeVisible()

        await alarm.click()
        // The alarm view is the module's dashboard plus the alarm.
        await expect(page).toHaveURL(/\/islanding\?alarm=[\w-]+$/)
        await expect(page.getByRole('region', { name: 'Islands' })).toBeVisible()
        const details = page.getByRole('region', { name: 'Alarm details' })
        await expect(details).toBeVisible()
        await expect(details.getByText('Detected by')).toBeVisible()
        await expect(details.getByRole('cell', { name: 'init', exact: true })).toBeVisible()

        // The map flew to the island, and offers the way back.
        const back = page.getByRole('region', { name: 'Grid view' }).getByRole('button', { name: 'Back' })
        await expect(back).toBeVisible()
        await back.click()
        await expect(back).toBeHidden()

        // Operator actions land in the alarm's event log, pushed back down the socket.
        await details.getByRole('button', { name: 'Acknowledge' }).click()
        await expect(details.getByRole('cell', { name: 'acknowledge', exact: true })).toBeVisible()

        await details.getByRole('textbox', { name: 'Annotation' }).fill('seen in e2e')
        await details.getByRole('button', { name: 'Annotate' }).click()
        await expect(details.getByRole('cell', { name: 'seen in e2e' })).toBeVisible()

        // Closing it leaves the dashboard as it was.
        await details.getByRole('button', { name: 'Close alarm details' }).click()
        await expect(details).toBeHidden()
        await expect(page).toHaveURL(/\/islanding$/)
        await expect(page.getByRole('region', { name: 'Islands' })).toBeVisible()

        // The island colours and legend are the islanding dashboard's overlay:
        // on the map here, and gone once the dashboard is closed. Waited for: the island
        // seen at the start may be an earlier test's, and the detector's 10 s window
        // holds both splits, and the reset between them, for a while: it finds none then.
        const legend = page.getByRole('region', { name: 'Grid view' }).getByLabel('Map legend')
        await expect(legend.getByText('Island 1', { exact: true })).toBeVisible({ timeout: 30_000 })
        await page.getByRole('button', { name: 'Close the dashboard' }).click()
        await expect(page).toHaveURL(/\/$/)
        await expect(page.getByRole('region', { name: 'Islands' })).toHaveCount(0)
        await expect(legend.getByText('Island 1', { exact: true })).toHaveCount(0)
    })

    test('the alarm history lists the recorded alarms, dated, and opens one', async ({ page }) => {
        // The grid monitor always records its alarms (the `records` recorder); the test above raised one.
        await page.goto('/')
        const alarms = page.getByRole('region', { name: 'Alarms' })
        const history = alarms.getByRole('button', { name: 'History' })
        await history.click()
        await expect(history).toHaveAttribute('aria-pressed', 'true')
        await expect(alarms.getByRole('button', { name: /silenced/ })).toHaveCount(0)
        const footer = alarms.locator('footer')
        await expect(footer).toHaveText(/^Since \d{4}-\d\d-\d\d · \d+ alarms/, { timeout: 15_000 })
        const row = alarms.getByRole('row', { name: /islanding-detection/ }).first()
        await expect(row).toBeVisible()
        await expect(row).toContainText(/^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d/) // dated: a week spans days

        // A week further back.
        const since = (await footer.textContent())!.slice(6, 16)
        await alarms.getByRole('button', { name: 'A week older' }).click()
        const older = new Date(Date.parse(since) - 7 * 24 * 3600 * 1000)
        const pad = (n: number) => String(n).padStart(2, '0')
        await expect(footer).toContainText(`Since ${older.getFullYear()}-${pad(older.getMonth() + 1)}-${pad(older.getDate())}`)

        // A row opens its alarm on its module's dashboard, as the list's rows do.
        await row.click()
        await expect(page).toHaveURL(/\/islanding\?alarm=[\w-]+$/)
        await expect(page.getByRole('region', { name: 'Alarm details' })).toBeVisible()

        // Back to the list.
        await history.click()
        await expect(history).toHaveAttribute('aria-pressed', 'false')
        await expect(alarms.getByRole('button', { name: /silenced/ })).toBeVisible()
    })

    test('a status row opens its module\'s dashboard, and the map stays mounted', async ({ page }) => {
        await page.goto('/')
        // Tag the canvas: had the map been remounted, the canvas would be a new
        // element without the tag. Navigate by links, not page.goto, which
        // would reload the app and pass trivially.
        await expect.poll(() => litPixels(page)).toBeGreaterThan(1000)
        await gridCanvas(page).evaluate((canvas) => canvas.setAttribute('data-e2e-mount', 'first'))

        await page
            .getByRole('region', { name: 'Status' })
            .getByRole('link', { name: 'islanding-detection' })
            .click({ timeout: 60_000 })
        await expect(page).toHaveURL(/\/islanding$/)
        await expect(page.getByRole('region', { name: 'Islands' })).toBeVisible()
        await expect(gridCanvas(page)).toHaveAttribute('data-e2e-mount', 'first')

        await page.getByRole('link', { name: 'Monitor', exact: true }).click()
        await expect(page.getByRole('region', { name: 'Islands' })).toHaveCount(0)
        await expect(gridCanvas(page)).toHaveCount(1)
        await expect(gridCanvas(page)).toHaveAttribute('data-e2e-mount', 'first')
    })

    test('the dashboard goes under the map or beside it, and the choice is kept', async ({ page }) => {
        await page.goto('/islanding')
        const map = page.getByRole('region', { name: 'Grid view' })
        const islands = page.getByRole('region', { name: 'Islands' })
        await expect(islands).toBeVisible()
        const under = (await islands.boundingBox())!
        expect(under.y).toBeGreaterThan((await map.boundingBox())!.y + 100)

        await page.getByRole('button', { name: 'Dashboard beside the map' }).click()
        await expect(islands).toBeVisible()
        const mapBox = (await map.boundingBox())!
        await expect.poll(async () => (await islands.boundingBox())!.x).toBeGreaterThanOrEqual(mapBox.x + mapBox.width)

        await page.reload()
        await expect(page.getByRole('button', { name: 'Dashboard beside the map' })).toHaveAttribute('aria-pressed', 'true')
        await page.getByRole('button', { name: 'Dashboard under the map' }).click()
        await expect(page.getByRole('button', { name: 'Dashboard under the map' })).toHaveAttribute('aria-pressed', 'true')
    })

    test('the past is reached from live, chosen by typing or on the slider, and kept between dashboards', async ({ page }) => {
        // Needs no recorder of frames: this is the way there, not what is read there.
        await page.goto('/oscillations')
        const player = page.getByRole('region', { name: 'Player' })
        const back = player.getByRole('button', { name: 'Back to live' }) // the bar's, which shows only in the past
        await expect(back).toHaveCount(0)
        await player.getByRole('button', { name: 'History' }).click({ timeout: 60_000 })
        await expect(page).toHaveURL(/\/oscillations\?time=past&at=/)
        await expect(back).toBeVisible()
        await expect(player.getByRole('button', { name: 'History' })).toHaveCount(0)
        await expect(player.getByRole('button', { name: '15 min around the time shown' })).toHaveAttribute('aria-pressed', 'true')

        // A typed time, in the browser's own time zone (the runner's, as this test's), moves the playhead.
        const typed = player.getByLabel('Date and time shown')
        const earlier = new Date(Math.floor(Date.now() / 1000) * 1000 - 3_600_000)
        const two = (n: number) => String(n).padStart(2, '0')
        const value = `${earlier.getFullYear()}-${two(earlier.getMonth() + 1)}-${two(earlier.getDate())}T${two(earlier.getHours())}:${two(earlier.getMinutes())}:${two(earlier.getSeconds())}`
        await typed.fill(value)
        await typed.press('Enter')
        await expect(page).toHaveURL(new RegExp(`at=${encodeURIComponent(earlier.toISOString().slice(0, 19))}`))

        // A wider span, panned back: the playhead is then out of it, and the way forward is open.
        await player.getByRole('button', { name: '6 h around the time shown' }).click()
        await expect(player.getByRole('button', { name: '6 h around the time shown' })).toHaveAttribute('aria-pressed', 'true')
        await player.getByRole('button', { name: 'Earlier' }).click()
        await expect(player.getByRole('button', { name: 'Later' })).toBeEnabled()
        await expect(player.getByText('The time shown is later →')).toBeVisible()

        // The time travels with a move to another dashboard, and live is one click away.
        await page
            .getByRole('region', { name: 'Status' })
            .getByRole('link', { name: 'islanding-detection' })
            .click({ timeout: 60_000 })
        await expect(page).toHaveURL(/\/islanding\?time=past&at=/)
        await back.click()
        await expect(page).toHaveURL(/\/islanding$/)
        await expect(back).toHaveCount(0)
    })

    test('a panel that is not a dashboard opens full size from its expand icon', async ({ page }) => {
        await page.goto('/')
        await page.getByRole('link', { name: 'Open Frequency full size' }).click()
        await expect(page).toHaveURL(/\/time-window$/)
        await expect(page.getByText('Measurements', { exact: true })).toBeVisible()
    })

    test('/islanding is a dashboard beside the map, not a page of its own', async ({ page }) => {
        await page.goto('/islanding')
        // The shell's map and docks, and the dashboard's own under the map.
        for (const dock of ['Grid view', 'Frequency', 'Status', 'Alarms', 'Islands', 'Voltage phasors']) {
            await expect(page.getByRole('region', { name: dock })).toBeVisible()
        }
        await expect(page.getByRole('region', { name: 'Islands' }).getByRole('cell', { name: /System/ })).toBeVisible({ timeout: 60_000 })
        // Overview's docks are not on it.
        await expect(page.getByRole('region', { name: 'Line outages' })).toHaveCount(0)
    })

    test('/oscillations is a dashboard beside the map, with a socket of its own', async ({ page }) => {
        const sockets: string[] = []
        page.on('websocket', (ws) => sockets.push(new URL(ws.url()).pathname))
        await page.goto('/oscillations')
        for (const dock of ['Grid view', 'Status', 'Alarms', 'Oscillations', /^Mode( \d+)? shape$/]) {
            await expect(page.getByRole('region', { name: dock })).toBeVisible()
        }
        await expect.poll(() => sockets.some((path) => path.endsWith('/api/oscillations/ws'))).toBe(true)
        // The status rows of the two modules behind it link here.
        await expect(page.getByRole('region', { name: 'Status' }).getByRole('link', { name: 'mode-bank' })).toHaveAttribute('href', /\/oscillations$/, { timeout: 60_000 })
    })

    for (const [path, title] of [
        ['/time-window', 'Measurements'],
        ['/phasors', 'Voltage phasors'],
        ['/line-outage', 'Line outages'],
        ['/app-status', 'Status'],
    ]) {
        test(`${path} renders its panel full size`, async ({ page }) => {
            await page.goto(path)
            await expect(page.getByText(title, { exact: true }).first()).toBeVisible()
            // Connected and past the waiting notice: the panel is showing data.
            // A page with two panels shows two notices, hence a count.
            await expect(page.getByText('Waiting for state…')).toHaveCount(0)
            await expect(page.getByText(/Cannot reach the server|Lost connection/)).toBeHidden()
        })
    }
})
