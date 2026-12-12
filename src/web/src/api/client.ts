// /ui/api 的 fetch 包裝：same-origin cookie；POST 帶 X-FileAtlas: 1；401 → 通知回登入頁。
// 只提供 GET 與 login / logout 兩個 POST；寫入限制仍由後端（WEB_TOOLS）保證。

export class HttpError extends Error {
  readonly status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
    this.name = 'HttpError'
  }
}

type Params = Record<string, string | number | null | undefined>

let unauthorizedHandler: ((message: string | null) => void) | null = null

/** 任何 API（登入除外）回 401 時呼叫：session 失效、閒置逾時都會走到這裡。 */
export function onUnauthorized(fn: (message: string | null) => void): void {
  unauthorizedHandler = fn
}

const BASE = 'api'

export function buildUrl(path: string, params?: Params): string {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v !== null && v !== undefined && v !== '') qs.set(k, String(v))
  }
  const q = qs.toString()
  return BASE + path + (q ? `?${q}` : '')
}

async function request<T>(method: 'GET' | 'POST', path: string, params?: Params, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json', 'X-FileAtlas': '1' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const res = await fetch(buildUrl(path, params), {
    method,
    credentials: 'same-origin',
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  let data: unknown = null
  try {
    data = await res.json()
  } catch {
    data = null
  }
  if (!res.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail
    const msg = typeof detail === 'string' ? detail : `HTTP ${res.status}`
    if (res.status === 401 && path !== '/login') unauthorizedHandler?.(path === '/me' ? null : msg)
    throw new HttpError(res.status, msg)
  }
  return data as T
}

export const api = {
  get: <T>(path: string, params?: Params) => request<T>('GET', path, params),
  login: (username: string, password: string) =>
    request<{ user: string; display: string }>('POST', '/login', undefined, { username, password }),
  logout: () => request<{ ok: boolean }>('POST', '/logout', undefined, {}),
}

export function targetPath(target: string, suffix: string): string {
  return `/targets/${encodeURIComponent(target)}${suffix}`
}
