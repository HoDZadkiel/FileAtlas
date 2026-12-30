// @vitest-environment jsdom
// 升級後視窗比服務早開啟；提示不自己更新，使用者會以為服務壞了。
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, type App } from 'vue'

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('../api', () => ({ api: { get, post } }))
import FoldersView from './FoldersView.vue'

const folder = {
  name: '文件', root: 'D:\\docs', enabled: true, rename: false, remove: 'none', display_mode: 'clear', scan: null, files: 3,
  cron: '0 */6 * * *', full_cron: null, min_display: 'clear', auto_approve: false, advanced: [], synced: true, sensitive_builtin: [],
}
const list = { items: [folder], digest: 'd', editable: true, reason: null, unknown: null, config: 'c', can_pick: false, sensitive_builtin: [] }
let responding: boolean
let app: App
let el: HTMLElement
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms)
const statusCalls = () => get.mock.calls.filter(([path]) => path === '/status').length

beforeEach(async () => {
  vi.useFakeTimers()
  responding = false
  get.mockReset().mockImplementation((path: string) => Promise.resolve(path === '/status' ? { responding } : list))
  post.mockReset().mockResolvedValue({ ok: true })
  el = document.createElement('div')
  app = createApp(FoldersView)
  app.component('RouterLink', { render: () => null })
  app.mount(el)
  await wait(0)
})
afterEach(() => {
  window.dispatchEvent(new Event('fileatlas:shown'))
  app.unmount()
  vi.useRealTimers()
})

it('沒有掃描在等待時，服務啟動後「服務沒有執行」的提示也會自己消失', async () => {
  expect(el.textContent).toContain('服務沒有執行')
  responding = true
  await wait(10_000)
  expect(el.textContent).not.toContain('服務沒有執行')
})

it('視窗關到系統匣再打開：清掉上一次的結果，期間不查狀態', async () => {
  const button = [...el.querySelectorAll('button')].find((b) => b.textContent?.includes('停用'))!
  button.click()
  await wait(0)
  expect(el.querySelector('[role="status"].alert')).not.toBeNull()
  window.dispatchEvent(new Event('fileatlas:hidden'))
  await wait(0)
  const before = statusCalls()
  await wait(60_000)
  expect(statusCalls()).toBe(before)
  responding = true
  window.dispatchEvent(new Event('fileatlas:shown'))
  await wait(0)
  expect(el.querySelector('[role="status"].alert')).toBeNull()
  expect(el.textContent).not.toContain('服務沒有執行')
})
