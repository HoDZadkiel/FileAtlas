import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, buildUrl, HttpError, onUnauthorized, targetPath } from './client'

function respond(status: number, body: unknown) {
  return vi.fn(async () => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))
}

describe('api client', () => {
  let handler: ReturnType<typeof vi.fn<(message: string | null) => void>>

  beforeEach(() => {
    handler = vi.fn<(message: string | null) => void>()
    onUnauthorized(handler)
  })
  afterEach(() => vi.unstubAllGlobals())

  it('builds relative urls and drops empty params', () => {
    expect(buildUrl('/targets', { a: 'x y', b: '', c: null, d: 0 })).toBe('api/targets?a=x+y&d=0')
    expect(targetPath('my nas/1', '/tree')).toBe('/targets/my%20nas%2F1/tree')
  })

  it('GET sends same-origin credentials and the X-FileAtlas header', async () => {
    const f = respond(200, { ok: 1 })
    vi.stubGlobal('fetch', f)
    await expect(api.get('/me')).resolves.toEqual({ ok: 1 })
    const [, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(init.method).toBe('GET')
    expect(init.credentials).toBe('same-origin')
    expect((init.headers as Record<string, string>)['X-FileAtlas']).toBe('1')
  })

  it('login POSTs JSON with X-FileAtlas', async () => {
    const f = respond(200, { user: 'alice', display: 'clear' })
    vi.stubGlobal('fetch', f)
    await api.login('alice', 'pw')
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('api/login')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>)['X-FileAtlas']).toBe('1')
    expect(JSON.parse(String(init.body))).toEqual({ username: 'alice', password: 'pw' })
  })

  it('401 on a data request calls the unauthorized handler with a timeout message', async () => {
    vi.stubGlobal('fetch', respond(401, { detail: 'session 已失效' }))
    await expect(api.get('/targets')).rejects.toBeInstanceOf(HttpError)
    expect(handler).toHaveBeenCalledWith('登入已逾時，請重新登入')
  })

  it('401 on /me returns to login without a message; 401 on login does not', async () => {
    vi.stubGlobal('fetch', respond(401, { detail: 'x' }))
    await expect(api.get('/me')).rejects.toMatchObject({ status: 401 })
    expect(handler).toHaveBeenLastCalledWith(null)
    handler.mockClear()
    await expect(api.login('a', 'b')).rejects.toMatchObject({ status: 401, message: 'x' })
    expect(handler).not.toHaveBeenCalled()
  })

  it('a failed connection is explained in Chinese instead of the browser message', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('Failed to fetch'))))
    await expect(api.get('/targets')).rejects.toMatchObject({ status: 0, message: expect.stringContaining('連不上 FileAtlas') })
  })

  it('non-JSON errors fall back to the HTTP status', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('oops', { status: 500 })))
    await expect(api.get('/targets')).rejects.toMatchObject({ status: 500, message: 'HTTP 500' })
    expect(handler).not.toHaveBeenCalled()
  })
})
