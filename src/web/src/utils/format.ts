// 顯示用格式化（大小、時間、數字）。
import { t } from '@/i18n'

export { formatNumber } from '@/i18n'

const UNITS = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']

export function formatBytes(n: number | null | undefined): string {
  if (n === null || n === undefined || Number.isNaN(n)) return '—'
  let v = n
  let i = 0
  while (Math.abs(v) >= 1024 && i < UNITS.length - 1) {
    v /= 1024
    i += 1
  }
  const s = i === 0 ? String(v) : v.toFixed(Math.abs(v) < 10 ? 1 : 0)
  return `${s} ${UNITS[i]}`
}

/** 占整體的百分比；有大小但不到 1% 時寫「<1%」，不會看起來像沒有占用。 */
export function formatShare(size: number | null | undefined, total: number | null | undefined): string {
  const p = total ? ((size ?? 0) / total) * 100 : 0
  return p > 0 && p < 1 ? '<1%' : `${Math.round(p)}%`
}

const pad = (x: number) => String(x).padStart(2, '0')

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** 相對時間（「3 分鐘前」）；超過 30 天改顯示日期。now 可注入以便測試。 */
export function formatRelative(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return '—'
  const at = new Date(iso).getTime()
  if (Number.isNaN(at)) return iso
  const sec = Math.round((now - at) / 1000)
  if (sec < 0) return formatTime(iso)
  if (sec < 60) return t('common.time.now')
  const min = Math.floor(sec / 60)
  if (min < 60) return t('common.time.minutes', { count: min })
  const hr = Math.floor(min / 60)
  if (hr < 24) return t('common.time.hours', { count: hr })
  const day = Math.floor(hr / 24)
  if (day <= 30) return t('common.time.days', { count: day })
  return formatTime(iso).slice(0, 10)
}

/** 路徑的上一層（根目錄為 ""）。 */
export function parentPath(path: string): string {
  const i = path.lastIndexOf('/')
  return i < 0 ? '' : path.slice(0, i)
}

/** 日期欄（YYYY-MM-DD，使用者的時區）轉成 ISO 字串給後端。 */
export function dateInputToIso(value: string): string | null {
  if (!value) return null
  const d = new Date(`${value}T00:00:00`)
  return Number.isNaN(d.getTime()) ? null : d.toISOString()
}
