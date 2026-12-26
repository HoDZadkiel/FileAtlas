// 進階設定（D53）：設定檔的值 ⇄ 表單。只送出改過的項目，沒碰的不會因為畫面的限制或格式而被改寫。
import type { FileRule, FolderSettings, TagRule } from './api'
import { parseCron, toCron, type Schedule } from './schedule'

export interface RuleForm {
  tag: string
  ext: string
  mime: string
  glob: string
}

export interface OptionsForm {
  exclude: string
  include: string
  builtinExclude: boolean
  depth: number | ''
  sensitive: string
  full: boolean
  fullSchedule: Schedule
  interval: number
  limited: boolean
  from: string
  to: string
  contentIndex: boolean
  snippet: boolean
  snippetChars: number
  sha256: boolean
  historyDays: number
  quarantineDays: number
  hashOver: number
  hashChunk: number
  tags: RuleForm[]
  replaceable: RuleForm[]
  identical: boolean
  deletePercent: number
  maxRemove: number
  confirmFiles: number
  confirmMib: number
  idle: number
  networkErrors: number
  listTimeout: number
  clockSkew: number
  readLimit: number | ''
  symlinks: boolean
  caseSensitive: boolean | null
  stableIds: boolean
}

/** 新增資料夾時的起始值，和 config.py 的預設相同。 */
export const DEFAULTS: FolderSettings = {
  exclude: [], include: ['**'], builtin_exclude: true, max_depth: null, sensitive_extra: [],
  full_cron: null, full_policy: { min_interval_hours: 24, window: null },
  content_index: false, text_snippet: false, text_snippet_chars: 200, hash_sha256: false,
  history_days: 365, quarantine_days: 30, partial_hash_threshold_mib: 256, partial_hash_chunk_mib: 4,
  tag_rules: [], replaceable: [], replace_identical: false,
  delete_threshold: 0.3, max_remove_per_plan: 200, remove_confirm_files: 20, remove_confirm_bytes: 1024 ** 3, min_idle_minutes: 0,
  network_error_limit: 20, list_timeout_seconds: 120, clock_skew_seconds: 0, read_limit_mib_s: null,
  follow_symlinks: false, case_sensitive: null, inode_stable: true,
}

const MIB = 1024 ** 2
const round = (n: number): number => Number(n.toFixed(6)) // 0.07 × 100 會變成 7.000000000000001

const ruleToForm = (r: FileRule & { tag?: string }): RuleForm =>
  ({ tag: r.tag ?? '', ext: r.ext.join(', '), mime: r.mime.join(', '), glob: r.glob.join('\n') })
const ruleFromForm = (r: RuleForm): FileRule => ({ ext: commas(r.ext), mime: commas(r.mime), glob: lines(r.glob) })
export const emptyRule = (): RuleForm => ({ tag: '', ext: '', mime: '', glob: '' })
const filled = (r: RuleForm): boolean => Object.values(r).some((x: string) => x.trim() !== '')

export function toForm(s: FolderSettings): OptionsForm {
  const [from, to] = (s.full_policy.window ?? '01:00-06:00').split('-') as [string, string]
  return {
    exclude: s.exclude.join('\n'), include: s.include.join('\n'), builtinExclude: s.builtin_exclude,
    depth: s.max_depth ?? '', sensitive: s.sensitive_extra.join('\n'),
    full: s.full_cron !== null, fullSchedule: parseCron(s.full_cron ?? '0 4 * * sun'),
    interval: s.full_policy.min_interval_hours, limited: s.full_policy.window !== null, from, to,
    contentIndex: s.content_index, snippet: s.text_snippet, snippetChars: s.text_snippet_chars, sha256: s.hash_sha256,
    historyDays: s.history_days, quarantineDays: s.quarantine_days,
    hashOver: s.partial_hash_threshold_mib, hashChunk: s.partial_hash_chunk_mib,
    tags: s.tag_rules.map(ruleToForm), replaceable: s.replaceable.map(ruleToForm), identical: s.replace_identical,
    deletePercent: round(s.delete_threshold * 100), maxRemove: s.max_remove_per_plan, confirmFiles: s.remove_confirm_files,
    confirmMib: round(s.remove_confirm_bytes / MIB), idle: s.min_idle_minutes, networkErrors: s.network_error_limit,
    listTimeout: s.list_timeout_seconds, clockSkew: s.clock_skew_seconds, readLimit: s.read_limit_mib_s ?? '',
    symlinks: s.follow_symlinks, caseSensitive: s.case_sensitive, stableIds: s.inode_stable,
  }
}

const lines = (text: string): string[] => text.split('\n').map((x) => x.trim()).filter(Boolean)
const commas = (text: string): string[] => lines(text.replaceAll(',', '\n'))

export function fromForm(f: OptionsForm): FolderSettings {
  return {
    exclude: lines(f.exclude), include: lines(f.include), builtin_exclude: f.builtinExclude,
    max_depth: f.depth === '' ? null : f.depth, sensitive_extra: lines(f.sensitive),
    full_cron: f.full ? toCron(f.fullSchedule) : null,
    full_policy: { min_interval_hours: f.interval, window: f.limited ? `${f.from}-${f.to}` : null },
    content_index: f.contentIndex, text_snippet: f.snippet, text_snippet_chars: f.snippetChars, hash_sha256: f.sha256,
    history_days: f.historyDays, quarantine_days: f.quarantineDays,
    partial_hash_threshold_mib: f.hashOver, partial_hash_chunk_mib: f.hashChunk,
    tag_rules: f.tags.filter(filled).map((r): TagRule => ({ ...ruleFromForm(r), tag: r.tag.trim() })),
    replaceable: f.replaceable.filter(filled).map(ruleFromForm), replace_identical: f.identical,
    delete_threshold: round(f.deletePercent / 100), max_remove_per_plan: f.maxRemove, remove_confirm_files: f.confirmFiles,
    remove_confirm_bytes: Math.round(f.confirmMib * MIB), min_idle_minutes: f.idle, network_error_limit: f.networkErrors,
    list_timeout_seconds: f.listTimeout, clock_skew_seconds: f.clockSkew, read_limit_mib_s: f.readLimit === '' ? null : f.readLimit,
    follow_symlinks: f.symlinks, case_sensitive: f.caseSensitive, inode_stable: f.stableIds,
  }
}

/** after 中和 before 不同的項目；下一層的設定只留有變的那幾項。 */
export function changed<T extends object>(before: T, after: T): Partial<T> {
  const out: Partial<T> = {}
  for (const key of Object.keys(after) as (keyof T)[]) {
    const [a, b] = [before[key], after[key]]
    if (JSON.stringify(a) === JSON.stringify(b)) continue
    out[key] = b !== null && typeof b === 'object' && !Array.isArray(b) ? changed(a as object, b) as T[keyof T] : b
  }
  return out
}
