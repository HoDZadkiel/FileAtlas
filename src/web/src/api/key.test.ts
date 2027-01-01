// cookie 不分埠，本機其他埠上的程式也收得到：頁面另外持有 key，而且不能留在網址或標頭以外的地方。
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from './client'
import { readKey, saveKey, takeOpenedKey } from './key'

const calls: [string, RequestInit][] = []
let answer: () => Response
beforeEach(() => {
  localStorage.clear()
  calls.length = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => (calls.push([url, init]), answer())))
})
afterEach(() => vi.unstubAllGlobals())
const sent = () => (calls.at(-1)![1].headers as Record<string, string>)['X-FileAtlas-Key']

it('登入後每個要求都以標頭帶著 key，不放在網址', async () => {
  answer = () => new Response(JSON.stringify({ user: 'alice', display: 'clear', key: 'k1' }))
  await api.login('alice', 'pw')
  expect(sent()).toBeUndefined()
  await api.get('/targets')
  expect(sent()).toBe('k1')
  expect(calls.map(([url]) => url).join()).not.toContain('k1')
  await api.logout()
  expect(sent()).toBe('k1')
  expect(readKey()).toBeNull()
})

it('登入失效時清掉 key，但不清掉其他分頁剛登入的新 key', async () => {
  answer = () => new Response('{}', { status: 401 })
  saveKey('old')
  await expect(api.get('/targets')).rejects.toThrow()
  expect(readKey()).toBeNull()
  saveKey('old')
  answer = () => (saveKey('new'), new Response('{}', { status: 401 }))
  await expect(api.get('/targets')).rejects.toThrow()
  expect(readKey()).toBe('new')
})

it('從設定 App 的連結開啟：取出頁面帶來的 key，網址換回首頁，重新整理才不會再用一次連結', () => {
  history.replaceState(null, '', '/ui/open?t=ticket')
  document.head.append(Object.assign(document.createElement('meta'), { name: 'fileatlas-key', content: 'k2' }))
  takeOpenedKey()
  expect(readKey()).toBe('k2')
  expect(document.querySelector('meta[name="fileatlas-key"]')).toBeNull()
  expect(location.pathname + location.search).toBe('/ui/')
  saveKey('k3')
  takeOpenedKey() // 一般開啟：沒有帶 key，不影響原本的登入
  expect(readKey()).toBe('k3')
})
