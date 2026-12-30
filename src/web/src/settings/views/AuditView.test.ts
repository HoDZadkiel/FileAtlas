// @vitest-environment jsdom
// 有好幾份計畫時，紀錄要看得出拒絕或核准的是哪一份，事後才能追查。
import { afterEach, expect, it, vi } from 'vitest'
import { createApp, type App } from 'vue'

const { get } = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('../api', () => ({ api: { get }, buildUrl: () => '' }))
import AuditView from './AuditView.vue'

const row = { id: 1, ts: null, interface: 'app', api_key: null, caller: 'me', tool: 'plan.reject', status: 'ok', result_count: null, duration_ms: 1, error: null }
let app: App

async function show(r: object): Promise<string> {
  get.mockResolvedValue({ items: [{ ...row, ...r }], next_cursor: null })
  const el = document.createElement('div')
  app = createApp(AuditView)
  app.mount(el)
  await new Promise((done) => setTimeout(done, 0))
  return el.querySelector('table')!.textContent!
}
afterEach(() => app.unmount())

it('核准與拒絕的紀錄顯示計畫編號', async () => {
  expect(await show({ params: { plan_id: 7 } })).toContain('Plan #7')
})

it('失敗時計畫編號與原因都要看得到', async () => {
  const text = await show({ status: 'error', error: '計畫已經處理過', params: { plan_id: 7 } })
  expect(text).toContain('Plan #7')
  expect(text).toContain('計畫已經處理過')
})

it('與計畫無關的紀錄不顯示編號', async () => {
  expect(await show({ tool: 'key.create', params: { name: 'k' } })).not.toContain('Plan #')
})
