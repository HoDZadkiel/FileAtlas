// 狀態詞彙：後端固定的列舉值 → 顯示文字與色調。色調只是輔助，文字一律顯示（不只靠顏色區分）。

import { hasText, t } from '@/i18n'

export type Tone = 'neutral' | 'info' | 'success' | 'warning' | 'danger' | 'accent' | 'muted'

export interface Label {
  text: string
  tone: Tone
}

/** 文字在語言檔的 common.labels.<name>；用 getter 讀取，切換語言時畫面會跟著更新。 */
const table = (name: string, tones: Record<string, Tone>) =>
  Object.fromEntries(Object.entries(tones).map(([k, tone]) => [k, { get text() { return t(`common.labels.${name}.${k}`) }, tone }])) as Record<string, Label>

export const CHANGE = table('change', {
  added: 'success',
  modified: 'info',
  moved: 'accent',
  deleted: 'danger',
  meta_changed: 'muted',
  quarantined: 'danger',
  renamed: 'info', // 搬移但仍在同一個資料夾（後端的 renamed）
})

// 搬移的判定方式（surveyor/moves.py）
export const MOVE_METHOD = table('moveMethod', {
  inode: 'muted',
  hash: 'muted',
  parent: 'muted',
})

/** 變更紀錄的標籤：同一個資料夾內的搬移顯示為改名。 */
export function changeLabel(c: { change: string; renamed?: boolean }): Label {
  return label(CHANGE, c.renamed ? 'renamed' : c.change)
}

export const PLAN_STATUS = table('planStatus', {
  suggested: 'muted',
  pending_approval: 'warning',
  approved: 'info',
  rejected: 'muted',
  executing: 'info',
  succeeded: 'success',
  failed: 'danger',
  partially_done: 'warning',
  undone: 'muted',
})

export const OP_STATUS = table('opStatus', {
  pending: 'muted',
  running: 'info',
  done: 'success',
  succeeded: 'success',
  failed: 'danger',
  skipped: 'muted',
  undone: 'muted',
  cancelled: 'muted', // 使用者核准時取消（D64）
})

export const OPS = table('ops', {
  mkdir: 'neutral',
  move: 'accent',
  rename: 'info',
  remove: 'danger',
  remove_permanent: 'danger', // 後端是 op=remove、permanent=true（D42）
  replace: 'warning', // 搬移／改名的 replace=true：舊檔移入隔離區（D25）
})

export const opKey = (o: { op: string; permanent?: boolean }): string => (o.op === 'remove' && o.permanent ? 'remove_permanent' : o.op)

export const PLAN_MODE = table('planMode', {
  observe: 'muted',
  organize: 'info',
  full: 'warning',
  custom: 'accent',
})

export const SCAN_STATUS = table('scanStatus', {
  queued: 'muted',
  deferred: 'muted',
  running: 'info',
  succeeded: 'success',
  failed: 'danger',
  suspicious: 'warning',
  skipped: 'muted',
})

export const SCAN_MODE = table('scanMode', { list: 'neutral', incremental: 'neutral', full: 'accent' })

export const SCAN_TRIGGER = table('scanTrigger', { cron: 'neutral', manual: 'neutral', executor: 'neutral', agent: 'neutral', catchup: 'neutral' })

export function label(map: Record<string, Label>, key: string | null | undefined): Label {
  if (!key) return { text: '—', tone: 'muted' }
  return map[key] ?? { text: key, tone: 'muted' }
}

// ---- 本機設定 App（M15b，D43）----------------------------------------------

// API key 的移除權限（D38、D41、D42）
export const REMOVE_LEVEL = table('removeLevel', {
  none: 'muted',
  safe: 'warning',
  permanent: 'danger',
})

// 權限的預設組合；custom＝不是任何預設組合
export const KEY_PRESET = table('keyPreset', {
  observe: 'muted',
  organize: 'info',
  full: 'warning',
  custom: 'accent',
})

// 掃描資料夾（D45）：權限上限用一般說法，設定值放在括號
export const FOLDER_LEVEL = table('folderLevel', {
  observe: 'muted',
  organize: 'info',
  full: 'warning',
  custom: 'accent',
})

export const FOLDER_STATE = table('folderState', { disabled: 'muted', never: 'muted', auto: 'warning' })

export const DISPLAY_MODE = table('displayMode', { clear: 'neutral', masked: 'warning' })

// 使用教學的步驟（settings/views/GuideView.vue）
export const SETUP_STEP = table('setupStep', { done: 'success', todo: 'muted' })

export const KEY_STATE = table('keyState', { active: 'success', disabled: 'warning', revoked: 'muted' })

// audit_log 的結果（services/atlas.py、cli.py、app/server.py）
export const AUDIT_STATUS = table('auditStatus', {
  ok: 'success',
  unauthorized: 'danger',
  forbidden: 'warning',
  bad_request: 'warning',
  not_found: 'muted',
  error: 'danger',
  cancelled: 'muted',
})

export const AUDIT_INTERFACE = table('auditInterface', {
  rest: 'neutral',
  'mcp-stdio': 'neutral',
  'mcp-http': 'neutral',
  web: 'neutral',
  cli: 'accent',
  app: 'accent',
  executor: 'info',
})

// audit_log 的動作名稱（services 的 tool、cli.py、app/server.py、store/audit.py）；不認得的照原文顯示

export function auditTool(tool: string): string {
  const [step, op] = tool.split('.')
  if (op && (step === 'execute' || step === 'undo')) return t(`common.labels.auditStep.${step}`, { op: textOr(`common.labels.opName.${op}`, op) })
  return textOr(`common.labels.auditTool.${tool}`, tool)
}

const textOr = (key: string, fallback: string): string => (hasText(key) ? t(key) : fallback)

// 擷取特徵的分組與欄位（extractors/plugins/*.py）；不認得的照原文顯示
export const featureGroup = (name: string): string => textOr(`common.labels.featureGroup.${name}`, name)
export const featureField = (name: string): string => textOr(`common.labels.featureField.${name}`, name)

export function featureValue(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—'
  if (typeof v === 'boolean') return t(v ? 'common.yes' : 'common.no')
  return typeof v === 'object' ? JSON.stringify(v) : String(v)
}
