// 本機設定 App 的 API（M15b，D43）：同源 cookie；寫入一律 POST 並帶 X-FileAtlas-App: 1。
// 安全限制（只接受 127.0.0.1、一次性 token、不提供 purge；核准只有計畫確認視窗有）由後端 app/server.py 保證。
import { HttpError, send } from '@/api/client'

type Params = Record<string, string | number | boolean | null | undefined>

export function buildUrl(path: string, params?: Params): string {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v !== null && v !== undefined && v !== '') qs.set(k, String(v))
  }
  const q = qs.toString()
  return 'api' + path + (q ? `?${q}` : '')
}

async function request<T>(method: 'GET' | 'POST', path: string, params?: Params, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (method === 'POST') headers['X-FileAtlas-App'] = '1'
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
    throw new HttpError(res.status, typeof detail === 'string' ? detail : `HTTP ${res.status}`)
  }
  return data as T
}

export const api = {
  get: <T>(path: string, params?: Params) => request<T>('GET', path, params),
  post: <T>(path: string, params?: Params, body?: unknown) => request<T>('POST', path, params, body ?? {}),
}

export interface ServiceStatus {
  platform: string | null
  resident: string | null
  resident_installed: boolean
  ephemeral_running: boolean
  ephemeral_pid: number | null
  port: number
  responding: boolean
  version: string | null
  config: string
  config_error: string | null
  run_mode: string
  idle_minutes: number
  user: string
  lan_urls: string[]
}

export interface ConnectInfo {
  command: string
  args: string[]
  config: string | null
  url: string
  lan_urls: string[]
  windows: boolean
}

export interface PortInfo {
  digest: string
  config: string
  editable: boolean
  reason: string | null
  port: number
  lan: boolean
  ask: boolean
  windows: boolean
}

export interface TargetInfo {
  name: string
  enabled: boolean
  root: string
  max_rename: boolean
  max_remove: string
  min_display: string
}

export interface FolderInfo {
  name: string
  root: string
  enabled: boolean
  cron: string
  full_cron: string | null
  min_display: string
  rename: boolean
  remove: string
  auto_approve: boolean
  advanced: string[]
  synced: boolean
  files: number | null
  scan: { id: number; status: string; mode: string; notes: string | null; scanned: number; queued_at: string | null; finished_at: string | null } | null
}

export interface FolderList {
  digest: string
  config: string
  editable: boolean
  reason: string | null
  can_pick: boolean
  items: FolderInfo[]
}

export interface DirItem {
  name: string
  path: string
  files: number
  size: number
  has_dirs: boolean
}

export type Scope = Record<string, string[]>

/** 資料夾上限比 key 嚴格時，這把 key 在該資料夾的實際權限 */
export interface KeyLimit { target: string; preset: string; rename: boolean; remove: string; display: string }

export interface ApiKeyInfo {
  name: string
  prefix: string
  revoked: boolean
  disabled: boolean
  limited: KeyLimit[]
  targets: string[] | null
  preset: string
  rename: boolean
  remove: string
  display: string
  can_trigger_scan: boolean
  scope: Scope | null
  created: string | null
}

/** 計畫確認視窗（D54） */
export interface PendingPlan { id: number; title: string; target: string }

export interface PlanDetail extends PendingPlan {
  rationale: string | null
  status: string
  notes: string | null
  caller: string | null
  created: string | null
  root: string
  removal: { files: number; bytes: number }
  permanent: boolean
  permanent_files: number
  problems: string[]
  service_running: boolean
  ops: { seq: number; op: string; source: string | null; dest: string | null; size: number | null; permanent: boolean; replace: boolean; status: string; error: string | null }[]
}

export interface AuditItem {
  id: number
  ts: string | null
  interface: string
  api_key: string | null
  caller: string | null
  tool: string
  status: string
  result_count: number | null
  duration_ms: number | null
  error: string | null
  params: Record<string, unknown> | null
}
