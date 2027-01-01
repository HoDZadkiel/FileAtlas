// @vitest-environment jsdom
// key 設成 full 但資料夾上限是 observe 時，畫面若不說明，使用者會以為 key 壞了；重新產生會讓舊 key 失效，不能一按就執行。
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, type App } from 'vue'

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('../api', () => ({ api: { get, post } }))
import KeysView from './KeysView.vue'

const key = {
  name: 'k', prefix: 'fa_old', revoked: false, disabled: false, targets: ['報表'], preset: 'full', rename: true, remove: 'safe',
  display: 'clear', can_trigger_scan: false, scope: null, created: null,
  limited: [{ target: '報表', preset: 'observe', rename: false, remove: 'none', display: 'clear' }],
}
let app: App
let el: HTMLElement
let keys = [key]
const settle = () => new Promise((r) => setTimeout(r, 0))
async function click(text: string): Promise<void> {
  const b = [...el.querySelectorAll('button')].find((x) => x.textContent?.trim() === text)
  if (!b) throw new Error(`沒有按鈕：${text}`)
  b.click()
  await settle()
}

beforeEach(async () => {
  keys = [key]
  get.mockReset().mockImplementation((p: string) => Promise.resolve(
    p === '/keys' ? { items: keys } : p === '/targets' ? { items: [] } : { command: 'fileatlas', args: ['mcp'], config: null, url: 'u', lan_urls: [], windows: true }))
  post.mockReset().mockResolvedValue({ key })
  el = document.createElement('div')
  app = createApp(KeysView)
  app.component('RouterLink', { render: () => null })
  app.mount(el)
  await settle()
})
afterEach(() => app.unmount())

it('說明哪個資料夾讓 key 的權限變低', () => {
  expect(el.textContent).toContain('報表 的資料夾上限較低，實際是：observe')
})

it('白名單的每個資料夾各自一行，看不見的字元顯示成代碼：檢查 key 時才看得出開放了什麼', async () => {
  keys = [{ ...key, scope: { 報表: ['合約\u202e', '2024、公開', ''] } } as unknown as typeof key]
  await click('停用')
  await settle()
  expect(el.textContent).toContain('報表 的白名單')
  expect([...el.querySelectorAll('.scope-dir')].map((x) => x.textContent)).toEqual(['合約<U+202E>', '2024、公開', '/'])
})

it('重新產生要先確認，之後顯示新的 key', async () => {
  await click('重新產生')
  expect(post).not.toHaveBeenCalled()
  expect(el.textContent).toContain('舊的 key 會立即失效')
  post.mockResolvedValue({ key, plaintext: 'fa_new_secret' })
  await click('確定重新產生')
  expect(post).toHaveBeenCalledWith('/keys/k/rotate')
  expect(el.textContent).toContain('fa_new_secret')
})

it('停用中的 key 仍在清單上，可以重新啟用', async () => {
  keys = [{ ...key, disabled: true }]
  await click('停用')
  expect(post).toHaveBeenLastCalledWith('/keys/k/disable')
  await settle()
  expect(el.textContent).toContain('已停用')
  await click('啟用')
  expect(post).toHaveBeenLastCalledWith('/keys/k/enable')
})
