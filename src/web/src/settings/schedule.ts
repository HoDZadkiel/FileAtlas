// 掃描排程：把常見的 cron 換成「每天／每週＋時間」，其他寫法保留原文讓使用者直接編輯。
// 星期一律寫英文縮寫：後端（APScheduler）的數字 0 是星期一，和一般 crontab 不同，看數字容易弄錯。
import { t } from '@/i18n'

export const WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const
export type Weekday = (typeof WEEKDAYS)[number]

export interface Schedule {
  kind: 'daily' | 'weekly' | 'custom'
  time: string // HH:MM
  day: Weekday
  raw: string
}

export function parseCron(expr: string): Schedule {
  const custom: Schedule = { kind: 'custom', time: '03:00', day: 'mon', raw: expr }
  const m = /^(\d{1,2}) (\d{1,2}) \* \* (\*|[a-z]{3})$/i.exec(expr.trim())
  if (!m) return custom
  const [minute, hour, day] = [Number(m[1]), Number(m[2]), m[3]!.toLowerCase()]
  if (minute > 59 || hour > 23) return custom
  const time = `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`
  if (day === '*') return { ...custom, kind: 'daily', time }
  return (WEEKDAYS as readonly string[]).includes(day) ? { ...custom, kind: 'weekly', time, day: day as Weekday } : custom
}

export function toCron(s: Schedule): string {
  if (s.kind === 'custom') return s.raw.trim()
  const [hour, minute] = s.time.split(':').map(Number)
  return `${minute} ${hour} * * ${s.kind === 'daily' ? '*' : s.day}`
}

export function describeCron(expr: string): string {
  const s = parseCron(expr)
  if (s.kind === 'custom') return expr
  if (s.kind === 'daily') return t('app.schedule.daily', { time: s.time })
  return t('app.schedule.weekly', { day: t(`app.weekday.${s.day}`), time: s.time })
}

/** 由資料夾路徑建議名稱：名稱只能用英數與 . _ -，中文資料夾名稱沒有可用的字就用 folder。 */
export function suggestName(path: string, used: string[]): string {
  const last = path.replace(/[\\/]+$/, '').split(/[\\/]/).pop() ?? ''
  const base = last.replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^[-.]+|[-.]+$/g, '') || 'folder'
  let name = base
  for (let i = 2; used.includes(name); i++) name = `${base}-${i}`
  return name
}
