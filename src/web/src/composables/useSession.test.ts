// 共用電腦上按了登出就離開：cookie 只有伺服器能清除，要求失敗時不能說已經登出。
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import { markSeen, readKey, saveKey } from '@/api/key'
import { useSession } from './useSession'

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status })
const { state, load, logout, selectTarget, leavePage } = useSession()
let answer: () => Promise<Response>

async function signedIn(): Promise<void> {
  vi.stubGlobal('fetch', vi.fn(async (url: string) =>
    url.endsWith('/logout') ? answer() : json(200, url.endsWith('/me') ? { user: 'alice', display: 'clear', op_mode: null, idle_minutes: 30 } : { items: [] })))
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

// 登出或換帳號只在一個分頁發生，其他分頁還留著上一個帳號的檔名與路徑。
describe('其他分頁與閒置', () => {
  const otherTab = (key: string | null) => {
    saveKey(key)
    window.dispatchEvent(new StorageEvent('storage'))
  }

  it('在其他分頁登出，這裡也回到登入頁', async () => {
    saveKey('a')
    await signedIn()
    otherTab(null)
    expect(state).toMatchObject({ phase: 'login', me: null, targets: [], loginMessage: '已登出' })
  })

  it('在其他分頁換了帳號，先清掉畫面再載入新帳號的資料', async () => {
    saveKey('a')
    await signedIn()
    vi.stubGlobal('fetch', vi.fn(async (url: string) =>
      json(200, url.endsWith('/me') ? { user: 'bob', display: 'masked', op_mode: null, idle_minutes: 30 } : { items: [] })))
    otherTab('b')
    expect(state).toMatchObject({ phase: 'login', me: null })
    await vi.waitFor(() => expect(state).toMatchObject({ phase: 'ready', me: { user: 'bob' } }))
  })

  it('閒置到伺服器設定的時間就清掉畫面；其他分頁還在使用時不算閒置', async () => {
    saveKey('a')
    await signedIn()
    const start = Date.now()
    const now = vi.spyOn(Date, 'now')
    now.mockReturnValue(start + 29 * 60_000)
    markSeen() // 其他分頁查詢成功
    now.mockReturnValue(start + 31 * 60_000)
    document.dispatchEvent(new Event('visibilitychange'))
    expect(state.phase).toBe('ready')
    now.mockReturnValue(start + 59 * 60_000)
    document.dispatchEvent(new Event('visibilitychange'))
    expect(state).toMatchObject({ phase: 'login', me: null, loginMessage: '登入已逾時，請重新登入' })
    expect(readKey()).toBeNull()
    now.mockRestore()
  })
})
