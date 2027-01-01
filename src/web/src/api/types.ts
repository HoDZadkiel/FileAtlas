// /ui/api/* 的回傳型別（對應 services/atlas.py 的 tool 回傳）。masked 時部分欄位不存在。

export type DisplayMode = 'clear' | 'masked'
export type Kind = 'file' | 'dir'

export interface Access {
  target: string
  op_mode: string
  display: DisplayMode
}

/** 資料時間與需要提醒的狀況（D62）：依 codes 以介面語言顯示。沒有 codes 只表示掃描照預定進行。 */
export interface IndexInfo {
  as_of: string | null
  codes?: readonly string[]
}

export interface Me {
  user: string
  display: DisplayMode
  op_mode: string | null
  idle_minutes: number
}

export interface TargetItem {
  name: string
  op_mode: string
  display: DisplayMode
  text_search: boolean
  files: number
  dirs: number
  size: number
  root?: string
  last_scan: { status: string; finished: string | null } | null
  index?: IndexInfo
}

export interface EntryView {
  id: number
  name: string
  path: string
  kind: Kind
  size: number | null
  modified: string | null
  ext?: string | null
  mime?: string | null
  files?: number
  dirs?: number
}

export interface TreeNode extends EntryView {
  children?: TreeNode[]
  more?: { count: number; size: number }
}

export interface TreeResponse {
  access: Access
  tree: TreeNode
}

export interface FilesResponse {
  access: Access
  items: EntryView[]
  total: number
  next_cursor: string | null
}

export interface RecentChange {
  change: string
  at: string | null
  renamed?: boolean
  from?: string | null
  to?: string | null
}

export interface FileEntry extends EntryView {
  created: string | null
  is_sensitive: boolean
  is_placeholder: boolean
  needs_recheck: boolean
  tags?: string[]
  hash?: { xxh3_128: string | null; sha256: string | null; partial: boolean | null }
  features?: Record<string, Record<string, unknown> | null>
  owner?: string | null
  recent_changes: RecentChange[]
}

export interface FileResponse {
  access: Access
  entry: FileEntry
}

export interface DupGroup {
  size: number
  copies: number
  wasted: number
  confidence: 'exact' | 'partial'
  files: EntryView[]
}

export interface DupsResponse {
  access: Access
  items: DupGroup[]
  total_groups: number
  total_wasted: number
  next_cursor: string | null
}

export interface ChangeItem {
  change: string
  kind: Kind
  at: string | null
  size: number | null
  path: string
  old_path?: string | null
  method?: string | null
  children_moved?: number
  run_id: number | null
  plan_id: number | null
  renamed: boolean
}

export interface ChangesResponse {
  access: Access
  since: string
  until: string
  summary: Record<string, number>
  first_scan_hidden?: number
  items: ChangeItem[]
  next_cursor: string | null
}

export interface StatsResponse {
  access: Access
  summary: EntryView
  by_type: { ext: string; files: number; size: number }[]
  largest: EntryView[]
  stale: { older_than_days: number; files: number; size: number; largest: EntryView[] }
}

export interface ScanRun {
  id: number
  status: string
  trigger: string
  mode: string
  started: string | null
  finished: string | null
  scanned: number
  added: number
  modified: number
  moved: number
  deleted: number
  pending_deletions: number
  errors: number
  notes?: string | null
}

export interface ScanStatusResponse {
  access: Access
  runs: ScanRun[]
  latest_errors: { type: string; path: string | null; message?: string | null }[]
}

export interface PlanSummary {
  plan_id: number
  status: string
  title: string
  created: string | null
  ops: Record<string, number>
  permanent?: number
  replace?: number
}

export interface PlansResponse {
  access: Access
  items: PlanSummary[]
}

export interface PlanOpView {
  seq: number
  op: string
  status: string
  source?: string
  dest?: string
  permanent?: boolean
  replace?: boolean
  error?: string
}

export interface PlanDetail {
  plan_id: number
  status: string
  title: string
  rationale: string | null
  mode: string
  created: string
  next_step: string
  ops: PlanOpView[]
  permanent_files?: number
  approval_phrase?: string
}
