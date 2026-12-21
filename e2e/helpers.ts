import { execSync } from 'node:child_process'
import path from 'node:path'

import { expect, test, type Page } from '@playwright/test'

const REPO_ROOT = path.resolve(__dirname, '..')

/** The compose services running now; empty when the server under test is
 *  something else (a bare `docker run`, minikube). */
export function composeServices(): string[] {
  try {
    const out = execSync('docker compose ps --services --status running', {
      cwd: REPO_ROOT,
      stdio: ['ignore', 'pipe', 'ignore'],
    })
    return out.toString().split('\n').map((s) => s.trim()).filter(Boolean)
  } catch {
    return []
  }
}

/** Whether the server under test is the compose stack's (on :8000), so a
 *  spec may stop and start its services. */
export function underCompose(service: string): boolean {
  const base = process.env.E2E_BASE_URL
  const composeServer = !base || /\/\/(127\.0\.0\.1|localhost):8000\/?$/.test(base)
  return composeServer && composeServices().includes(service)
}

export function compose(args: string): void {
  execSync(`docker compose ${args}`, { cwd: REPO_ROOT, stdio: 'ignore' })
}

/** Pick `option` from the shadcn select labelled `label`. */
export async function choose(page: Page, label: string, option: string): Promise<void> {
  await page.getByRole('combobox', { name: label }).click()
  await page.getByRole('option', { name: option, exact: true }).click()
  await expect(page.getByRole('combobox', { name: label })).toHaveText(option)
}

/** The sample grid's two lines into Gamma: out, they split Gamma (with its own
 *  generator) off from Alpha and Beta, which the detector calls an island. */
const GAMMA_LINES = ['Alpha-Gamma 400 kV line', 'Beta-Gamma 400 kV line']

/**
 * Split the grid through the CIM graph app, the graph's one writer, as a visitor
 * on the grid page would. Runs against the three-substation sample grid (CI sets
 * PSWAMP_CIM_PATH to it); on any other grid, or a read-only graph, the test is
 * skipped, since which lines island what is the grid's own business.
 */
export async function islandGamma(page: Page, clientId: string) {
  await expect
    .poll(async () => (await page.request.get('/api/cim-graph/layout')).status(), { timeout: 60_000 })
    .toBe(200)
  const layout = await (await page.request.get('/api/cim-graph/layout')).json()
  const lines = GAMMA_LINES.map((name) =>
    layout.branches.find((branch: { name: string }) => branch.name === name),
  )
  test.skip(lines.some((line) => !line), 'needs the sample grid (PSWAMP_CIM_PATH)')
  for (const line of lines) {
    const answer = await page.request.post(`/api/cim-graph/lines/${line.mrid}?client_id=${clientId}`, {
      data: { open: true },
    })
    test.skip(!answer.ok(), `the graph cannot be edited: ${answer.status()}`)
  }
}

/** Put the grid back as it was loaded. */
export async function resetGrid(page: Page, clientId: string) {
  await page.request.post(`/api/cim-graph/reset?client_id=${clientId}`)
}
