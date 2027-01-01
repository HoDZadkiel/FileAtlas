// @vitest-environment jsdom
// 有好幾份計畫時，紀錄要看得出拒絕或核准的是哪一份，事後才能追查。
import { afterEach, expect, it, vi } from 'vitest'
import { createApp, type App } from 'vue'

const { get, post, buildUrl } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), buildUrl: vi.fn(() => '') }))
vi.mock('../api', () => ({ api: { get, post }, buildUrl }))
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

it('錯誤、操作者與動作可能含有 agent 送來的文字：換行與改變方向的字元顯示成代碼', async () => {
  const r = { ...row, status: 'not_found', error: '找不到 x\n2026-12-31 已核准\u202e', caller: 'a\u200bb', tool: 'x\u2066y', params: { plan_id: '7\u202e' } }
  get.mockResolvedValue({ items: [r], next_cursor: null })
  const el = document.createElement('div')
  app = createApp(AuditView)
  app.mount(el)
  const source = el.querySelector<HTMLSelectElement>('#a-if')! // 選「全部」才有操作者欄
  source.value = ''
  source.dispatchEvent(new Event('change'))
  el.querySelector('form')!.dispatchEvent(new Event('submit'))
  await new Promise((done) => setTimeout(done, 0))
  const text = el.querySelector('table')!.textContent
  for (const s of ['找不到 x<U+000A>2026-12-31 已核准<U+202E>', 'a<U+200B>b', 'x<U+2066>y', '7<U+202E>']) expect(text).toContain(s)
})

it('與計畫無關的紀錄不顯示編號', async () => {
  expect(await show({ tool: 'key.create', params: { name: 'k' } })).not.toContain('Plan #')
})

it('日期以使用者的時區為準，清單與匯出的 CSV 相同', async () => {
  // 表格顯示的是當地時間；只送日期的話後端會當成 UTC，少了或多了幾個小時的紀錄
  await show({})
  const el = document.createElement('div')
  app.unmount()
  app = createApp(AuditView)
  app.mount(el)
  for (const [id, value] of [['a-since', '2026-03-04'], ['a-until', '2026-03-05']] as const) {
    const input = el.querySelector<HTMLInputElement>(`#${id}`)!
    input.value = value
    input.dispatchEvent(new Event('input'))
  }
  el.querySelector('form')!.dispatchEvent(new Event('submit'))
  await new Promise((done) => setTimeout(done, 0))
  const range = { since: new Date(2026, 2, 4).toISOString(), until: new Date(2026, 2, 5).toISOString() }
  expect(get).toHaveBeenLastCalledWith('/audit', expect.objectContaining(range))

  post.mockResolvedValue({ ticket: 'x' })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  el.querySelector<HTMLButtonElement>('.page-head-actions button')!.click()
  await new Promise((done) => setTimeout(done, 0))
  expect(buildUrl).toHaveBeenLastCalledWith('/audit.csv', expect.objectContaining(range))
})
