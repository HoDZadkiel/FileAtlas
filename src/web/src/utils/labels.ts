// 狀態詞彙：後端固定的列舉值 → 顯示文字與色調。色調只是輔助，文字一律顯示（不只靠顏色區分）。

export type Tone = 'neutral' | 'info' | 'success' | 'warning' | 'danger' | 'accent' | 'muted'

export interface Label {
  text: string
  tone: Tone
}

const table = (m: Record<string, [string, Tone]>) =>
  Object.fromEntries(Object.entries(m).map(([k, [text, tone]]) => [k, { text, tone }])) as Record<string, Label>

export const CHANGE = table({
  added: ['新增', 'success'],
  modified: ['修改', 'info'],
  moved: ['搬移', 'accent'],
  deleted: ['刪除', 'danger'],
  metadata: ['屬性', 'muted'],
})

// 搬移的判定方式（surveyor/moves.py）
export const MOVE_METHOD = table({
  inode: ['依 inode 判定', 'muted'],
  hash: ['依 hash 判定', 'muted'],
  parent: ['隨上層資料夾搬移', 'muted'],
})

export const PLAN_STATUS = table({
  suggested: ['建議（僅匯出）', 'muted'],
  pending_approval: ['待核准', 'warning'],
  approved: ['已核准', 'info'],
  rejected: ['已拒絕', 'muted'],
  executing: ['執行中', 'info'],
  succeeded: ['已執行', 'success'],
  failed: ['失敗', 'danger'],
  partially_done: ['部分完成', 'warning'],
  undone: ['已還原', 'muted'],
})

export const OP_STATUS = table({
  pending: ['待執行', 'muted'],
  running: ['執行中', 'info'],
  done: ['完成', 'success'],
  succeeded: ['完成', 'success'],
  failed: ['失敗', 'danger'],
  skipped: ['略過', 'muted'],
  undone: ['已還原', 'muted'],
})

export const OPS = table({
  mkdir: ['建立資料夾', 'neutral'],
  move: ['搬移', 'accent'],
  rename: ['改名', 'info'],
  remove: ['移除（入隔離區）', 'danger'],
})

export const PLAN_MODE = table({
  observe: ['observe（僅匯出腳本）', 'muted'],
  organize: ['organize（mkdir／move／rename）', 'info'],
  full: ['full（含 remove）', 'warning'],
})

export const SCAN_STATUS = table({
  queued: ['排隊中', 'muted'],
  deferred: ['延後', 'muted'],
  running: ['執行中', 'info'],
  succeeded: ['成功', 'success'],
  failed: ['失敗', 'danger'],
  suspicious: ['可疑（待確認）', 'warning'],
  skipped: ['略過', 'muted'],
})

export const SCAN_MODE = table({ incremental: ['增量', 'neutral'], full: ['全量', 'accent'] })

export const SCAN_TRIGGER = table({ cron: ['排程', 'neutral'], manual: ['手動', 'neutral'], executor: ['Plan 執行後', 'neutral'] })

export function label(map: Record<string, Label>, key: string | null | undefined): Label {
  if (!key) return { text: '—', tone: 'muted' }
  return map[key] ?? { text: key, tone: 'muted' }
}

// ---- 本機設定 App（M15b，D43）----------------------------------------------

// API key 的移除權限（D38、D41、D42）
export const REMOVE_LEVEL = table({
  none: ['不可移除', 'muted'],
  safe: ['安全移除（入 .fileatlasdelete）', 'warning'],
  permanent: ['永久移除（無法復原）', 'danger'],
})

// 權限的預設組合；custom＝不是任何預設組合
export const KEY_PRESET = table({
  observe: ['observe（只能提建議）', 'muted'],
  organize: ['organize（可改名搬移）', 'info'],
  full: ['full（含安全移除）', 'warning'],
  custom: ['自訂', 'accent'],
})

export const DISPLAY_MODE = table({ clear: ['真實檔名', 'neutral'], masked: ['masked（假名）', 'warning'] })

export const KEY_STATE = table({ active: ['有效', 'success'], revoked: ['已撤銷', 'muted'] })

// audit_log 的結果（services/atlas.py、cli.py、app/server.py）
export const AUDIT_STATUS = table({
  ok: ['成功', 'success'],
  unauthorized: ['驗證失敗', 'danger'],
  forbidden: ['權限不足', 'warning'],
  bad_request: ['參數錯誤', 'warning'],
  not_found: ['找不到', 'muted'],
  error: ['錯誤', 'danger'],
  cancelled: ['已取消', 'muted'],
})

export const AUDIT_INTERFACE = table({
  rest: ['REST', 'neutral'],
  'mcp-stdio': ['MCP（stdio）', 'neutral'],
  'mcp-http': ['MCP（HTTP）', 'neutral'],
  web: ['網頁', 'neutral'],
  cli: ['CLI', 'accent'],
  app: ['設定 App', 'accent'],
  executor: ['Executor', 'info'],
})
