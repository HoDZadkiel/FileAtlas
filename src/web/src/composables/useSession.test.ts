// 共用電腦上按了登出就離開：cookie 只有伺服器能清除，要求失敗時不能說已經登出。
import { afterEach, expect, it, vi } from 'vitest'
import { useSession } from './useSession'

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status })
const { state, load, logout } = useSession()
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
