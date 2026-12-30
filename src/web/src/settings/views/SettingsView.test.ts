// @vitest-environment jsdom
// 開放區域網路會讓其他電腦連進來：開關要顯示目前真正的狀態，打開前一定先確認。
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, type App } from 'vue'

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('../api', () => ({ api: { get, post } }))
import { HttpError } from '@/api/client'
import SettingsView from './SettingsView.vue'

const settings = {
  ephemeral_idle_minutes: 5, audit_days: 365, extract_workers: 4, extract_batch: 64, batch_dirs: 50, mtime_granularity_s: 2,
  web: { idle_minutes: 30, max_session_hours: 12, max_failed_logins: 5, lockout_minutes: 15, secure_cookie: 'auto' },
  log: { format: 'text', level: 'INFO' },
}
const service = { platform: 'windows', resident_installed: false, ephemeral_running: false, responding: false }
let status: object
const info = { settings, port: 8765, lan: false, ask: true, windows: true, digest: 'd', editable: true, reason: null, config: 'c' }
let app: App
let el: HTMLElement
const flush = () => new Promise((r) => setTimeout(r, 0))
const toggle = (label: string) => el.querySelector<HTMLButtonElement>(`[role="switch"][aria-label="${label}"]`)!
const lan = () => toggle('從其他電腦連線')
const ask = () => toggle('執行計畫前先問我')
const autostart = () => toggle('登入時自動啟動')
const showing = (data: object) => get.mockImplementation((path: string) => Promise.resolve(path === '/status' ? status : data))
const type = (id: string, value: string) => {
  const input = el.querySelector<HTMLInputElement>(`#${id}`)!
  input.value = value
  input.dispatchEvent(new Event('input'))
}
const submit = () => el.querySelector('#idle')!.closest('form')!.dispatchEvent(new Event('submit', { cancelable: true }))
const button = (text: string) => [...el.querySelectorAll('button')].find((b) => b.textContent === text)!

beforeEach(async () => {
  status = service
  get.mockReset()
  showing(info)
  post.mockReset().mockResolvedValue({ restarted: true })
  el = document.createElement('div')
  app = createApp(SettingsView)
  app.component('RouterLink', { render: () => null })
  app.mount(el)
  await flush()
})
afterEach(() => app.unmount())

it('視窗關到系統匣再打開，不再顯示上一次的結果', async () => {
  ask().click()
  await flush()
  button('不再詢問').click()
  await flush()
  await flush()
  expect(el.querySelector('#settings-result')).not.toBeNull()
  window.dispatchEvent(new Event('fileatlas:hidden'))
  await flush()
  window.dispatchEvent(new Event('fileatlas:shown'))
  await flush()
  expect(el.querySelector('#settings-result')).toBeNull()
})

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
  showing({ ...info, lan: true })
  button('確定開放').click()
  await flush()
  await flush()
  expect(post).toHaveBeenLastCalledWith('/config/lan', undefined, { digest: 'd', enabled: true, confirm: true })
  expect(lan().getAttribute('aria-checked')).toBe('true')
  showing(info)
  lan().click()
  await flush()
  await flush()
  expect(post).toHaveBeenLastCalledWith('/config/lan', undefined, { digest: 'd', enabled: false, confirm: false })
  expect(lan().getAttribute('aria-checked')).toBe('false')
})

it('自動啟動就是常駐：開關顯示系統的實際狀態；臨時服務執行中不能開啟', async () => {
  expect(autostart().getAttribute('aria-checked')).toBe('false')
  status = { ...service, resident_installed: true, responding: true }
  autostart().click()
  await flush()
  await flush()
  expect(post).toHaveBeenLastCalledWith('/service/resident', { enable: true })
  expect(autostart().getAttribute('aria-checked')).toBe('true')
  status = { ...service, ephemeral_running: true, responding: true }
  autostart().click()
  await flush()
  await flush()
  expect(post).toHaveBeenLastCalledWith('/service/resident', { enable: false })
  expect(autostart().disabled).toBe(true)
  expect(el.textContent).toContain('請先關閉臨時')
})

it('只送出改過的項目；縮短保留天數要再確認', async () => {
  type('audit-days', '30')
  type('web-idle', '10')
  post.mockRejectedValueOnce(new HttpError(428, '超過 30 天的紀錄會被清除'))
  submit()
  await flush()
  await flush()
  const body = { digest: 'd', audit_days: 30, web: { idle_minutes: 10 } }
  expect(post).toHaveBeenLastCalledWith('/config/settings', undefined, { ...body, confirm: false })
  expect(el.textContent).toContain('超過 30 天的紀錄會被清除')
  button('確定縮短').click()
  await flush()
  expect(post).toHaveBeenLastCalledWith('/config/settings', undefined, { ...body, confirm: true })
})

it('切換別的開關時，填到一半的內容還在', async () => {
  type('idle', '20')
  status = { ...service, resident_installed: true }
  autostart().click()
  await flush()
  await flush()
  expect(el.querySelector<HTMLInputElement>('#idle')!.value).toBe('20')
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
  showing({ ...info, ask: false })
  button('不再詢問').click()
  await flush()
  await flush()
  expect(post).toHaveBeenLastCalledWith('/config/ask', undefined, { digest: 'd', ask: false, confirm: true })
  expect(ask().getAttribute('aria-checked')).toBe('false')
})
