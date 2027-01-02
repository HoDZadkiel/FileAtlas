// 本機設定 App 的 API（M15b，D43）：同源 cookie；寫入一律 POST 並帶 X-FileAtlas-App: 1。
// 安全限制（只接受 127.0.0.1、一次性 token、不提供 purge；核准只有計畫確認視窗有）由後端 app/server.py 保證。
import { HttpError, send } from '@/api/client'
import type { IndexInfo } from '@/api/types'

// cookie 不分埠，本機其他埠上的程式也收得到，所以後端另外要求只有這個頁面有的 key：
// 第一次載入時用網址 # 之後的領取憑證換（只給一次），存在 sessionStorage（分埠），重新整理後仍可用。
const KEY = 'fa_app_key'
const CLAIM = 'fa_app_claim'
let claiming: Promise<string> | null = null

/** 把 `#claim=…` 從網址拿掉並記下來，還沒領取就重新整理也能用。要在建立 router 之前呼叫，它會改寫 #。 */
export function takeClaim(): void {
  const m = /^#claim=([\w-]+)(\/.*)?$/.exec(location.hash)
  if (!m) return
  sessionStorage.setItem(CLAIM, m[1]!)
  sessionStorage.removeItem(KEY) // 上一次啟動留下的
  history.replaceState(null, '', `#${m[2] ?? '/'}`)
}

async function claim(): Promise<string> {
  const res = await send('api/session', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-FileAtlas-App': '1' },
    body: JSON.stringify({ claim: sessionStorage.getItem(CLAIM) ?? '' }), // 沒有時由後端回答要重新開啟
  })
  const data = (await res.json().catch(() => null)) as { key?: string; detail?: unknown } | null
  if (!res.ok || !data?.key) throw new HttpError(res.status, typeof data?.detail === 'string' ? data.detail : `HTTP ${res.status}`)
  sessionStorage.setItem(KEY, data.key)
  sessionStorage.removeItem(CLAIM)
  return data.key
}

function sessionKey(): string | Promise<string> {
  claiming ??= claim().finally(() => (claiming = null)) // 同時送出的要求共用一次領取
  return claiming
}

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
  const saved = sessionStorage.getItem(KEY)
  const headers: Record<string, string> = { Accept: 'application/json', 'X-FileAtlas-Key': saved ?? (await sessionKey()) }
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
  if (res.status === 401 && saved && sessionStorage.getItem(KEY) === saved) {
    sessionStorage.removeItem(KEY) // 同一個分頁、同一個埠留下的舊 key：重新領取一次
    return request(method, path, params, body)
  }
  if (!res.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail
    throw new HttpError(res.status, typeof detail === 'string' ? detail : `HTTP ${res.status}`, res.headers.get('X-FileAtlas-Confirm') ?? '')
  }
  return data as T
}

export const api = {
  get: <T>(path: string, params?: Params) => request<T>('GET', path, params),
  post: <T>(path: string, params?: Params, body?: unknown) => request<T>('POST', path, params, body ?? {}),
}

/** 版本與更新（D58）。 */
export interface UpdateState {
  current: string
  phase: 'idle' | 'checked' | 'downloading' | 'installing' | 'failed'
  latest: string | null
  newer: boolean
  size: number
  done: number
  error: string | null
  installed: boolean // 用 Windows 安裝程式安裝的，才能直接升級
  available: boolean // 這個版本有安裝程式與檢查碼
}

/** 不必查詢服務狀態就知道的部分，立即回應 */
export interface ServiceInfo {
  platform: string | null
  port: number
  config: string
  config_error: string | null
  run_mode: string
  idle_minutes: number
  user: string
  lan_urls: string[]
  folder_warning: string | null // 程式能被這台電腦的其他帳號改寫
}

/** 加上目前狀態：要查系統工具與埠，可能要一秒以上 */
export interface ServiceStatus extends ServiceInfo {
  resident: string | null
  resident_installed: boolean
  ephemeral_running: boolean
  ephemeral_pid: number | null
  responding: boolean // 已確認是自己的 FileAtlas
  foreign: boolean // 埠被別的程式占用，或無法確認是自己的 FileAtlas
  version: string | null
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
  unknown: string | null // 設定檔有不認得的欄位
  port: number
  lan: boolean
  ask: boolean
  windows: boolean
  settings: GeneralSettings
}

/** 「設定」頁可以修改的項目，欄位與設定檔相同（D53） */
export interface GeneralSettings {
  ephemeral_idle_minutes: number
  audit_days: number
  extract_workers: number
  extract_batch: number
  batch_dirs: number
  mtime_granularity_s: number
  web: { idle_minutes: number; max_session_hours: number; max_failed_logins: number; lockout_minutes: number; secure_cookie: 'auto' | boolean }
  log: { format: 'text' | 'json'; level: 'DEBUG' | 'INFO' | 'WARNING' | 'ERROR' }
}

export interface TargetInfo {
  name: string
  enabled: boolean
  root: string
  max_rename: boolean
  max_remove: string
  min_display: string
}

/** 比對檔案的規則：欄位之間要同時符合，同一欄位符合一個就算 */
export interface FileRule { ext: string[]; mime: string[]; glob: string[] }
export interface TagRule extends FileRule { tag: string }

/** 資料夾的進階設定；sensitive_extra 是內建敏感檔清單以外的 */
export interface FolderSettings {
  exclude: string[]
  include: string[]
  builtin_exclude: boolean
  max_depth: number | null
  sensitive_extra: string[]
  full_cron: string | null
  full_policy: { min_interval_hours: number; window: string | null }
  content_index: boolean
  text_snippet: boolean
  text_snippet_chars: number
  hash_sha256: boolean
  history_days: number
  quarantine_days: number
  partial_hash_threshold_mib: number
  partial_hash_chunk_mib: number
  tag_rules: TagRule[]
  replaceable: FileRule[]
  replace_identical: boolean
  delete_threshold: number
  max_remove_per_plan: number
  remove_confirm_files: number
  remove_confirm_bytes: number
  min_idle_minutes: number
  network_error_limit: number
  list_timeout_seconds: number
  clock_skew_seconds: number
  read_limit_mib_s: number | null
  follow_symlinks: boolean
  case_sensitive: boolean | null
  inode_stable: boolean
}

export interface FolderInfo extends FolderSettings {
  name: string
  root: string
  enabled: boolean
  cron: string
  sensitive_builtin: string[]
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
  unknown: string | null // 設定檔有不認得的欄位
  can_pick: boolean
  sensitive_builtin: string[]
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
  // unindexed：要移除的資料夾裡找到幾個沒有索引的檔案；unindexed_complete=false 表示沒有數完，至少這麼多
  removal: { files: number; bytes: number; unindexed: number; unindexed_complete: boolean }
  folder_removal: boolean // 會移除資料夾：其中沒有索引的內容也會一起移動
  permanent: boolean
  permanent_files: number
  problems: string[]
  whole: boolean // 取消部分步驟也不能核准，只能拒絕
  service_running: boolean
  index: IndexInfo | null // 只在等待核准時有：檔案清單可能少了較新的檔案（D62）
  skip: number[] // 數量、警告與問題沒有算進去的步驟：使用者取消勾選的（D64）
  // blocked_by：需要的那一步被取消，所以也不會執行；locked：單獨取消會讓看不到真實名稱的 AI 知道名稱存在
  ops: { seq: number; op: string; source: string | null; dest: string | null; size: number | null; permanent: boolean; replace: boolean; blocked_by: number | null; locked: boolean; status: string; error: string | null }[]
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
