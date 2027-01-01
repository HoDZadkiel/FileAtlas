// /ui/api 的 fetch 包裝：same-origin cookie 加上 X-FileAtlas-Key（見 key.ts）；POST 帶 X-FileAtlas: 1；401 → 通知回登入頁。
// 只提供 GET 與 login / logout 兩個 POST；寫入限制仍由後端（WEB_TOOLS）保證。

import { markSeen, readKey, saveKey } from '@/api/key'
import { currentLanguage, t } from '@/i18n'
import type { IndexInfo } from './types'

export class HttpError extends Error {
  readonly status: number
  readonly confirm: string // 428 時要再確認的是什麼（設定 App）
  constructor(status: number, message: string, confirm = '') {
    super(message)
    this.status = status
    this.confirm = confirm
    this.name = 'HttpError'
  }
}

/** fetch 本身失敗（斷網、服務沒有執行）：瀏覽器只給英文的 Failed to fetch，換成看得懂的說明。status 為 0。 */
export async function send(url: string, init: RequestInit): Promise<Response> {
  try {
    // 後端依這個標頭決定錯誤訊息的語言
    return await fetch(url, { ...init, headers: { ...init.headers, 'Accept-Language': currentLanguage() } })
  } catch {
    throw new HttpError(0, t('common.offline'))
  }
}

type Params = Record<string, string | number | null | undefined>

let unauthorizedHandler: ((message: string | null) => void) | null = null

/** 任何 API（登入除外）回 401 時呼叫：session 失效、閒置逾時都會走到這裡。 */
export function onUnauthorized(fn: (message: string | null) => void): void {
  unauthorizedHandler = fn
}

let indexHandler: ((target: string, index: IndexInfo) => void) | null = null

/** 每個查詢結果都附有資料時間與狀況（D62）：集中在這裡取出，新增頁面時不會漏掉。 */
export function onIndex(fn: (target: string, index: IndexInfo) => void): void {
  indexHandler = fn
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
  const key = readKey()
  if (key) headers['X-FileAtlas-Key'] = key
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const res = await send(buildUrl(path, params), {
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
    if (res.status === 401 && path !== '/login') {
      if (readKey() === key) saveKey(null) // 已失效；期間在其他分頁重新登入的新 key 要留著
      unauthorizedHandler?.(path === '/me' ? null : t('ui.sessionExpired'))
    }
    throw new HttpError(res.status, msg)
  }
  markSeen()
  const target = /^\/targets\/([^/]+)\//.exec(path)?.[1]
  const index = (data as { index?: IndexInfo } | null)?.index
  if (target && index) indexHandler?.(decodeURIComponent(target), index)
  return data as T
}

export const api = {
  get: <T>(path: string, params?: Params) => request<T>('GET', path, params),
  login: async (username: string, password: string) =>
    saveKey((await request<{ key: string }>('POST', '/login', undefined, { username, password })).key),
  logout: async () => {
    await request<{ ok: boolean }>('POST', '/logout', undefined, {})
    saveKey(null)
  },
}

export function targetPath(target: string, suffix: string): string {
  return `/targets/${encodeURIComponent(target)}${suffix}`
}
