// 共用電腦上按了登出就離開：cookie 只有伺服器能清除，要求失敗時不能說已經登出。
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import { useSession } from './useSession'

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status })
const { state, load, logout, selectTarget, leavePage } = useSession()
let answer: () => Promise<Response>

async function signedIn(): Promise<void> {
  vi.stubGlobal('fetch', vi.fn(async (url: string) =>
    url.endsWith('/logout') ? answer() : json(200, url.endsWith('/me') ? { user: 'alice', display: 'clear', op_mode: null } : { items: [] })))
  await load()
  expect(state.phase).toBe('ready')
}
afterEach(() => vi.unstubAllGlobals())

it('連不上或伺服器出錯時留在原畫面並回報失敗', async () => {
  for (const fail of [() => Promise.reject(new TypeError('Failed to fetch')), async () => json(500, {})]) {
    answer = fail
    await signedIn()
    await expect(logout()).rejects.toThrow()
    expect(state.phase).toBe('ready')
    expect(state.me?.user).toBe('alice')
  }
})

it('成功，或伺服器說登入早已失效（401）才顯示已登出', async () => {
  for (const status of [200, 401]) {
    answer = async () => json(status, {})
    await signedIn()
    await logout()
    expect(state).toMatchObject({ phase: 'login', me: null, loginMessage: '已登出' })
  }
})

it('資料時間與狀況跟著目前的 target 與頁面走', async () => {
  const index: Record<string, unknown> = {}
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.endsWith('/me')) return json(200, { user: 'alice', display: 'clear', op_mode: null })
    if (url.endsWith('/targets')) return json(200, { items: [{ name: 'a b', index: { as_of: 'T1', codes: ['overdue'] } }, { name: 'c' }] })
    return json(200, { index: index[url.split('/').pop()!] })
  }))
  await load()
  expect(state.index).toEqual({ as_of: 'T1', codes: ['overdue'] })
  index.tree = { as_of: 'T2', codes: ['path_unread'] }
  index.stats = { as_of: 'T2' }
  await api.get('/targets/a%20b/tree')
  await api.get('/targets/a%20b/stats')
  expect(state.index).toEqual({ as_of: 'T2', codes: ['path_unread'] }) // 後回來的結果不蓋掉這一頁已經知道的
  leavePage()
  expect(state.index).toEqual({ as_of: 'T2', codes: [] })
  await api.get('/targets/c/tree') // 不是目前的 target：換之前送出的查詢
  expect(state.index?.codes).toEqual([])
  selectTarget('c')
  expect(state.index).toBeNull()
})
