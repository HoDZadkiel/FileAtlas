// @vitest-environment jsdom
// 開放區域網路會讓其他電腦連進來：開關要顯示目前真正的狀態，打開前一定先確認。
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, type App } from 'vue'

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('../api', () => ({ api: { get, post } }))
import SettingsView from './SettingsView.vue'

const info = { port: 8765, lan: false, ask: true, windows: true, digest: 'd', editable: true, reason: null, config: 'c' }
let app: App
let el: HTMLElement
const flush = () => new Promise((r) => setTimeout(r, 0))
const toggle = (title: string) => el.querySelector<HTMLButtonElement>(`[aria-labelledby="${title}"] [role="switch"]`)!
const lan = () => toggle('lan-title')
const ask = () => toggle('ask-title')
const button = (text: string) => [...el.querySelectorAll('button')].find((b) => b.textContent === text)!

beforeEach(async () => {
  get.mockReset().mockResolvedValue(info)
  post.mockReset().mockResolvedValue({ restarted: true })
  el = document.createElement('div')
  app = createApp(SettingsView)
  app.component('RouterLink', { render: () => null })
  app.mount(el)
  await flush()
})
afterEach(() => app.unmount())

it('打開前先確認；取消就維持關閉，不送出任何變更', async () => {
  lan().click()
  await flush()
  expect(el.textContent).toContain('確定要開放區域網路')
  expect(lan().getAttribute('aria-checked')).toBe('false') // 還沒開放，不能先顯示成已開啟
  button('維持只限這台電腦').click()
  await flush()
  expect(post).not.toHaveBeenCalled()
  expect(lan().disabled).toBe(false)
})

it('確認後才開放，再按一次直接關閉', async () => {
  lan().click()
  await flush()
  get.mockResolvedValue({ ...info, lan: true })
  button('確定開放').click()
  await flush()
  await flush()
  expect(post).toHaveBeenLastCalledWith('/config/lan', undefined, { digest: 'd', enabled: true, confirm: true })
  expect(lan().getAttribute('aria-checked')).toBe('true')
  get.mockResolvedValue(info)
  lan().click()
  await flush()
  await flush()
  expect(post).toHaveBeenLastCalledWith('/config/lan', undefined, { digest: 'd', enabled: false, confirm: false })
  expect(lan().getAttribute('aria-checked')).toBe('false')
})

it('關閉「執行前先問我」要先確認；取消就維持詢問', async () => {
  ask().click()
  await flush()
  expect(ask().getAttribute('aria-checked')).toBe('true')
  button('維持先問我').click()
  await flush()
  expect(post).not.toHaveBeenCalled()
  ask().click()
  await flush()
  get.mockResolvedValue({ ...info, ask: false })
  button('不再詢問').click()
  await flush()
  await flush()
  expect(post).toHaveBeenLastCalledWith('/config/ask', undefined, { digest: 'd', ask: false, confirm: true })
  expect(ask().getAttribute('aria-checked')).toBe('false')
})
