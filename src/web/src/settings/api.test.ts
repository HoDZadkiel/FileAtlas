// @vitest-environment jsdom
// cookie 不分埠，所以後端要求每個 API 都帶只有這個頁面有的 key；key 只給一次，領兩次就會讓設定 App 打不開。
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, takeClaim } from './api'

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
const fetch = vi.fn()
const calls = () => fetch.mock.calls.map(([url, init]) => [url, init.headers['X-FileAtlas-Key']])

beforeEach(() => {
  sessionStorage.clear()
  history.replaceState(null, '', '/')
  fetch.mockReset()
  vi.stubGlobal('fetch', fetch)
})
afterEach(() => vi.unstubAllGlobals())

it('領取憑證在網址的 # 之後：記下來就從網址拿掉，領取時交給後端，用過就丟', async () => {
  sessionStorage.setItem('fa_app_key', 'old') // 上一次啟動留下的，不能拿來用
  history.replaceState(null, '', '#claim=C-1_x/approve')
  takeClaim()
  expect(location.hash).toBe('#/approve') // 計畫確認視窗靠這個判斷要顯示哪一頁
  takeClaim() // 還沒領取就重新整理
  fetch.mockImplementation((url: string) => Promise.resolve(json(url === 'api/session' ? { key: 'K' } : {})))
  await api.get('/keys')
  expect(JSON.parse(fetch.mock.calls[0]![1].body)).toEqual({ claim: 'C-1_x' })
  expect(calls()).toEqual([['api/session', undefined], ['api/keys', 'K']])
  expect({ ...sessionStorage }).toEqual({ fa_app_key: 'K' })

  history.replaceState(null, '', '#claim=C2')
  takeClaim()
  expect(location.hash).toBe('#/')
  history.replaceState(null, '', '#/service')
  takeClaim()
  expect(location.hash).toBe('#/service')
})

it('同時送出的要求只領取一次 key，之後都帶著它', async () => {
  fetch.mockImplementation((url: string) => Promise.resolve(json(url === 'api/session' ? { key: 'K' } : {})))
  await Promise.all([api.get('/keys'), api.get('/targets')])
  await api.post('/x')
  expect(calls()).toEqual([['api/session', undefined], ['api/keys', 'K'], ['api/targets', 'K'], ['api/x', 'K']])
})

it('留下來的舊 key 失效時重新領取一次；領不到就顯示原因，不能一直重試', async () => {
  sessionStorage.setItem('fa_app_key', 'old')
  fetch.mockImplementation((url: string, init: { headers: Record<string, string> }) => Promise.resolve(
    url === 'api/session' ? json({ key: 'new' }) : json({}, init.headers['X-FileAtlas-Key'] === 'new' ? 200 : 401)))
  await api.get('/keys')
  expect(calls().at(-1)).toEqual(['api/keys', 'new'])

  fetch.mockReset().mockImplementation(() => Promise.resolve(json({ detail: '請重新開啟' }, 401)))
  await expect(api.get('/keys')).rejects.toThrow('請重新開啟')
  expect(fetch).toHaveBeenCalledTimes(2)
})
