// @vitest-environment jsdom
// 回報問題時使用者會照「關於」念出版本：必須是正在執行的那一版，不能是寫死的文字。
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, type App } from 'vue'

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('../api', () => ({ api: { get, post } }))
import AboutView from './AboutView.vue'

let app: App
let el: HTMLElement
const settle = () => new Promise((r) => setTimeout(r, 0))

async function mount(): Promise<void> {
  el = document.createElement('div')
  app = createApp(AboutView)
  app.component('RouterLink', { render: () => null })
  app.mount(el)
  await settle()
}
const open = async () => {
  ;[...el.querySelectorAll('button')].find((b) => b.textContent!.includes('專案頁'))!.click()
  await settle()
}

beforeEach(() => {
  get.mockReset().mockResolvedValue({ current: '9.8.7' })
  post.mockReset().mockResolvedValue({ ok: true })
})
afterEach(() => app.unmount())

it('顯示後端回報的版本，而且不會連線檢查更新', async () => {
  await mount()
  expect(el.querySelector('dl')!.textContent).toContain('9.8.7')
  expect(get.mock.calls).toEqual([['/update']])
  expect(post).not.toHaveBeenCalled()
})

it('查不到版本時仍看得到作者與授權，並說明原因', async () => {
  get.mockRejectedValue(new Error('連線中斷'))
  await mount()
  expect(el.textContent).toContain('連線中斷')
  expect(el.querySelector('dl')!.textContent).toContain('Apache License 2.0')
})

it('按下按鈕才開啟專案頁，失敗時顯示原因', async () => {
  await mount()
  await open()
  expect(post.mock.calls).toEqual([['/open-project']])
  post.mockRejectedValue(new Error('打不開瀏覽器'))
  await open()
  expect(el.querySelector('[role="alert"]')!.textContent).toContain('打不開瀏覽器')
})
