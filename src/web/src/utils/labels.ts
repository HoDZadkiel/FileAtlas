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
  meta_changed: ['屬性', 'muted'],
  quarantined: ['移入隔離區', 'danger'],
  renamed: ['改名', 'info'], // 搬移但仍在同一個資料夾（後端的 renamed）
})

// 搬移的判定方式（surveyor/moves.py）
export const MOVE_METHOD = table({
  inode: ['依 inode 判定', 'muted'],
  hash: ['依 hash 判定', 'muted'],
  parent: ['隨上層資料夾搬移', 'muted'],
})

/** 變更紀錄的標籤：同一個資料夾內的搬移顯示為改名。 */
export function changeLabel(c: { change: string; renamed?: boolean }): Label {
  return label(CHANGE, c.renamed ? 'renamed' : c.change)
}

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
  remove_permanent: ['永久刪除（無法復原）', 'danger'], // 後端是 op=remove、permanent=true（D42）
  replace: ['取代既有檔案', 'warning'], // 搬移／改名的 replace=true：舊檔移入隔離區（D25）
})

export const opKey = (o: { op: string; permanent?: boolean }): string => (o.op === 'remove' && o.permanent ? 'remove_permanent' : o.op)

export const PLAN_MODE = table({
  observe: ['observe（僅匯出腳本）', 'muted'],
  organize: ['organize（mkdir／move／rename）', 'info'],
  full: ['full（含 remove）', 'warning'],
  custom: ['自訂權限', 'accent'],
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

// 掃描資料夾（D45）：權限上限用一般說法，設定值放在括號
export const FOLDER_LEVEL = table({
  observe: ['查詢與建議（observe）', 'muted'],
  organize: ['可以整理（organize）', 'info'],
  full: ['可以整理與移除（full）', 'warning'],
  custom: ['自訂', 'accent'],
})

export const FOLDER_STATE = table({ disabled: ['已停用', 'muted'], never: ['尚未掃描', 'muted'], auto: ['搬移改名自動核准', 'warning'] })

export const DISPLAY_MODE = table({ clear: ['真實檔名', 'neutral'], masked: ['masked（假名）', 'warning'] })

// 使用教學的步驟（settings/views/GuideView.vue）
export const SETUP_STEP = table({ done: ['已完成', 'success'], todo: ['尚未完成', 'muted'] })

export const KEY_STATE = table({ active: ['有效', 'success'], disabled: ['已停用', 'warning'], revoked: ['已撤銷', 'muted'] })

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

// audit_log 的動作名稱（services 的 tool、cli.py、app/server.py、store/audit.py）；不認得的照原文顯示
const AUDIT_TOOL: Record<string, string> = {
  list_targets: '列出 target',
  get_tree: '瀏覽目錄',
  search_files: '搜尋檔案',
  get_file_info: '查看檔案資訊',
  find_duplicates: '尋找重複檔',
  get_changes: '查詢變更歷史',
  get_stats: '查詢統計',
  get_scan_status: '查詢掃描狀態',
  trigger_scan: '觸發掃描',
  propose_plan: '提出 Plan',
  get_plan: '查看 Plan',
  list_plans: '列出 Plan',
  whoami: '確認登入身分',
  'web.login': '網頁登入',
  'web.logout': '網頁登出',
  'plan.approve': '核准 Plan',
  'plan.reject': '拒絕 Plan',
  'plan.export': '匯出 Plan 腳本',
  'plan.execute': '執行 Plan',
  'plan.undo': '還原 Plan',
  'plan.blocked': '擋下 Plan（未執行）',
  'plan.recover': '修復中斷的 Plan',
  'quarantine.restore': '從隔離區還原',
  'quarantine.purge': '清除隔離區',
  'runs.approve': '核准掃描的刪除',
  'runs.reject': '丟棄掃描的刪除',
  'history.prune': '清除過期的變更歷史',
  'apikey.create': '建立 API key',
  'apikey.edit': '修改 API key',
  'apikey.revoke': '撤銷 API key',
  'apikey.rotate': '重新產生 API key',
  'apikey.disable': '停用 API key',
  'apikey.enable': '啟用 API key',
  'user.add': '新增網頁帳號',
  'user.passwd': '變更網頁帳號密碼',
  'user.disable': '停用網頁帳號',
  'user.enable': '啟用網頁帳號',
  'user.unlock': '解除網頁帳號暫停',
  'app.start': '開啟設定 App',
  'app.apikey.create': '建立 API key',
  'app.apikey.edit': '修改 API key',
  'app.apikey.revoke': '撤銷 API key',
  'app.apikey.rotate': '重新產生 API key',
  'app.apikey.disable': '停用 API key',
  'app.apikey.enable': '啟用 API key',
  'app.target.create': '加入掃描資料夾',
  'app.target.edit': '修改掃描資料夾',
  'app.scan': '立即掃描',
  'app.config.open': '開啟設定檔',
  'app.config.port': '修改服務的埠',
  'app.config.lan': '開放或關閉區域網路連線',
  'app.service.resident_on': '啟用常駐服務',
  'app.service.resident_off': '停用常駐服務',
  'app.service.ephemeral_start': '啟動臨時服務',
  'app.service.ephemeral_stop': '停止臨時服務',
  'serve.ephemeral_start': '臨時服務開始執行',
  'serve.idle_exit': '臨時服務閒置結束',
  'mcp.idle_exit': 'MCP 閒置結束',
}

export function auditTool(tool: string): string {
  const [step, op] = tool.split('.')
  if (op && (step === 'execute' || step === 'undo')) return `${step === 'execute' ? '執行' : '還原'}：${OP_NAME[op] ?? op}`
  return AUDIT_TOOL[tool] ?? tool
}

const OP_NAME: Record<string, string> = { mkdir: '建立資料夾', move: '搬移', rename: '改名', remove: '移除' }

// 擷取特徵的分組與欄位（extractors/plugins/*.py）
export const FEATURE_GROUP: Record<string, string> = { content: '內文', pdf: 'PDF', office: 'Office 文件', image: '圖片', text: '文字檔' }

export const FEATURE_FIELD: Record<string, string> = {
  format: '格式',
  chars: '字數',
  truncated: '只擷取前段',
  unreadable: '無法讀取內文',
  encrypted: '已加密',
  pages: '頁數',
  slides: '投影片數',
  title: '標題',
  author: '作者',
  width: '寬（像素）',
  height: '高（像素）',
  exif_datetime: '拍攝時間',
  encoding: '編碼',
  line_count: '行數',
  binary: '二進位檔',
  snippet: '開頭內容',
}

export function featureValue(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—'
  if (typeof v === 'boolean') return v ? '是' : '否'
  return typeof v === 'object' ? JSON.stringify(v) : String(v)
}
