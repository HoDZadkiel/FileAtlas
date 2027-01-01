// @vitest-environment jsdom
// 服務啟動後要過幾秒才有回應，也會在畫面之外結束；畫面停在舊狀態，使用者會以為沒有成功而重複操作。
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, type App } from 'vue'

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('../api', () => ({ api: { get, post } }))
import ServiceView from './ServiceView.vue'

const stopped = {
  platform: 'windows', resident: null as string | null, resident_installed: false, ephemeral_running: false,
  ephemeral_pid: null, port: 8765, responding: false, version: null as string | null, foreign: false, config: 'c', config_error: null,
  run_mode: 'resident', idle_minutes: 5, user: 'u', lan_urls: [] as string[],
}
const booting = { ...stopped, resident: 'Running', resident_installed: true }
const running = { ...booting, responding: true, version: '0.1.0' }

let app: App
let el: HTMLElement
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms)
const toggle = (name: string) => el.querySelector<HTMLButtonElement>(`[role="switch"][aria-label="${name}"]`)!
const isOn = (name: string) => toggle(name).getAttribute('aria-checked') === 'true'
const modeText = () => el.querySelector('.kpi')?.textContent ?? ''

function mount(): void {
  app = createApp(ServiceView)
  app.component('RouterLink', { render: () => null })
  app.mount(el)
}

beforeEach(async () => {
  vi.useFakeTimers()
  get.mockReset().mockResolvedValue(stopped)
  post.mockReset().mockResolvedValue({ ok: true })
  el = document.createElement('div')
  mount()
  await wait(0)
})
afterEach(() => {
  app.unmount()
  vi.useRealTimers()
})

it('啟用常駐後，服務一有回應畫面就更新，不必按重新整理', async () => {
  get.mockResolvedValue(booting)
  toggle('常駐').click()
  await wait(3000)
  expect(post).toHaveBeenCalledWith('/service/resident', { enable: true })
  expect(modeText()).toContain('啟動中')
  get.mockResolvedValue(running)
  await wait(1000)
  expect(modeText()).toContain('正在使用埠 8765')
})

it('視窗關到系統匣後不再查狀態，重新打開時馬上更新', async () => {
  window.dispatchEvent(new Event('fileatlas:hidden'))
  await wait(0)
  get.mockClear()
  get.mockResolvedValue(running)
  await wait(60_000)
  expect(get).not.toHaveBeenCalled()
  window.dispatchEvent(new Event('fileatlas:shown'))
  await wait(0)
  expect(modeText()).toContain('正在使用埠 8765')
})

it('服務在畫面之外啟動或結束時，畫面會自己更新', async () => {
  get.mockResolvedValue(running)
  await wait(10_000)
  expect(modeText()).toContain('正在使用埠 8765')
  get.mockResolvedValue(stopped)
  await wait(10_000)
  expect(modeText()).toContain('未執行')
})

it('服務狀態還沒查到時，先顯示不必等的內容，不顯示開關', async () => {
  app.unmount()
  let answer: (s: typeof running) => void = () => {}
  const { platform, port, config, config_error, run_mode, idle_minutes, user, lan_urls } = running
  get.mockImplementation((path: string) => path === '/service'
    ? Promise.resolve({ platform, port, config, config_error, run_mode, idle_minutes, user, lan_urls })
    : new Promise((r) => (answer = r)))
  mount()
  await wait(0)
  expect(el.querySelector('.dl .cmd code')?.textContent).toBe('http://127.0.0.1:8765/mcp')
  expect(modeText()).toContain('確認中')
  expect(el.querySelector('[role="switch"]')).toBeNull() // 還不知道有沒有在執行：顯示「已關閉」是錯的，按了也可能重複啟動
  answer(running)
  await wait(0)
  expect(modeText()).toContain('正在使用埠 8765')
  expect(isOn('常駐')).toBe(true)
  expect(toggle('常駐').disabled).toBe(false)
})

it('服務執行中才能開啟網頁；開啟失敗時顯示原因', async () => {
  const button = () => [...el.querySelectorAll('button')].find((b) => b.textContent === '開啟網頁')!
  expect(button().disabled).toBe(true)
  get.mockResolvedValue(running)
  await wait(10_000)
  post.mockRejectedValueOnce(new Error('無法開啟瀏覽器'))
  button().click()
  await wait(0)
  expect(post).toHaveBeenCalledWith('/open-web', {})
  expect(el.querySelector('[role="alert"]')?.textContent).toContain('無法開啟瀏覽器')
})

it('埠被無法確認的程式占用時提出警告，不顯示成自己的服務', async () => {
  expect(el.querySelector('.alert-warning')).toBeNull()
  get.mockResolvedValue({ ...stopped, foreign: true })
  await wait(10_000)
  expect(modeText()).toContain('埠被其他程式占用')
  expect(el.querySelector('.alert-warning')?.textContent).toContain('重新產生')
  expect(el.querySelector('.alert-warning')?.textContent).toContain('8765')
})

it('離開頁面後不再查詢', async () => {
  app.unmount()
  const calls = get.mock.calls.length
  await wait(60_000)
  expect(get.mock.calls.length).toBe(calls)
  mount()
})

it('等待常駐啟用時，臨時服務不顯示啟動中', async () => {
  post.mockReturnValueOnce(new Promise(() => {}))
  toggle('常駐').click()
  await wait(1000)
  expect(modeText()).toContain('啟動中')
  expect(isOn('常駐')).toBe(true)
  expect(isOn('臨時')).toBe(false)
})

it('關閉開關會停止對應的服務', async () => {
  get.mockResolvedValue({ ...stopped, ephemeral_running: true, ephemeral_pid: 1, responding: true, version: '0.1.0' })
  await wait(10_000)
  expect(isOn('臨時')).toBe(true)
  expect(toggle('常駐').disabled).toBe(true) // 兩者只能擇一
  get.mockResolvedValue(stopped)
  toggle('臨時').click()
  await wait(0)
  expect(post).toHaveBeenCalledWith('/service/ephemeral', { start: false })
  expect(isOn('臨時')).toBe(false)
})

it('開啟失敗時開關回到關閉並顯示原因', async () => {
  post.mockRejectedValueOnce(new Error('埠被占用'))
  toggle('臨時').click()
  await wait(2000)
  expect(isOn('臨時')).toBe(false)
  expect(el.querySelector('[role="alert"]')?.textContent).toContain('埠被占用')
})

it('可以直接複製 MCP 端點，貼到 agent 的設定', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined)
  vi.stubGlobal('navigator', { clipboard: { writeText } })
  el.querySelector<HTMLButtonElement>('.dl .cmd button')!.click()
  await wait(0)
  expect(writeText).toHaveBeenCalledWith('http://127.0.0.1:8765/mcp')
  expect(el.querySelector('.dl .cmd')?.textContent).toContain('已複製')
  vi.unstubAllGlobals()
})

it('開放區域網路後，另外列出其他電腦要用的 MCP 端點；關閉後收起', async () => {
  const urls = () => [...el.querySelectorAll('.dl .cmd code')].map((c) => c.textContent)
  expect(urls()).toEqual(['http://127.0.0.1:8765/mcp'])
  get.mockResolvedValue({ ...running, lan_urls: ['http://192.168.1.20:8765/mcp'] })
  await wait(10_000)
  expect(urls()).toEqual(['http://127.0.0.1:8765/mcp', 'http://192.168.1.20:8765/mcp']) // 127.0.0.1 在其他電腦上連不到這裡
  get.mockResolvedValue(running)
  await wait(10_000)
  expect(urls()).toEqual(['http://127.0.0.1:8765/mcp'])
})
