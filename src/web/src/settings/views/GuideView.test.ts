// @vitest-environment jsdom
// 設定 App 自己的操作（加入資料夾、啟動服務）也會寫進紀錄；算進去的話，還沒連線的使用者會以為 agent 已經接好了。
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, type App } from 'vue'

const { get } = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('../api', () => ({ api: { get } }))
import GuideView from './GuideView.vue'

let app: App
let el: HTMLElement
let log: { interface: string }[] = []
const settle = () => new Promise((r) => setTimeout(r, 0))
const connectStep = () => [...el.querySelectorAll('ol.steps')[0]!.children].at(-1)!.textContent

async function mount(): Promise<void> {
  el = document.createElement('div')
  app = createApp(GuideView)
  app.component('RouterLink', { render: () => null })
  app.mount(el)
  await settle()
}

beforeEach(() => {
  get.mockReset().mockImplementation((p: string, q?: { interface?: string }) => Promise.resolve(
    p === '/audit' ? { items: log.filter((r) => q?.interface !== 'agent' || r.interface.startsWith('mcp')) }
      : p === '/status' ? { responding: '0.1.0' }
        : p === '/connect' ? { command: 'fileatlas', args: ['mcp'], config: null, url: 'u', lan_urls: [], windows: true } : { items: [] }))
})
afterEach(() => app.unmount())

it('只有設定 App 的操作時，「連接 agent」還沒完成', async () => {
  log = [{ interface: 'app' }]
  await mount()
  expect(connectStep()).toContain('尚未完成')
})

it('agent 成功呼叫過，「連接 agent」才算完成', async () => {
  log = [{ interface: 'app' }, { interface: 'mcp-http' }]
  await mount()
  expect(connectStep()).toContain('已完成')
})

it('隔離步驟要擋住資料夾裡已有自己權限的項目，並要求 agent 在自己的登入工作階段執行', async () => {
  // 只設定最上層時，已單獨分享或停用繼承的子資料夾仍然讀得到；和使用者同一個桌面的程式能操作使用者的視窗
  await mount()
  const steps = [...el.querySelectorAll('ol.steps')].at(-1)!
  const commands = [...steps.querySelectorAll('.cmd code')].map((c) => c.textContent)
  expect(commands).toEqual([
    'icacls "<資料夾位置>" /deny "agent:(OI)(CI)F" /T /C /L',
    'icacls "<資料夾位置>\\*" /deny "agent:F" /T /C /L',
    'Get-ChildItem "<資料夾位置>"',
    'Get-ChildItem "<資料夾位置>\\<子資料夾>"',
    'Get-Content "<資料夾位置>\\<子資料夾>\\<檔案>"',
  ])
  expect(steps.textContent).toContain('切換使用者')
  expect(el.textContent).toContain('/remove:d agent /T /C /L')
})
