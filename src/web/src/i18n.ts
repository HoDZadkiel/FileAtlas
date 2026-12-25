// 多語言（D49）：文字都在 src/fileatlas/locales/<語言>/*.json，開啟頁面時才載入，不編進 JS。
// key 的第一段是檔名（common／ui／app）。只有一種寫法的語言直接寫一句；要分單複數時用「單數 | 複數」。
import { createI18n } from 'vue-i18n'

export interface Texts { [key: string]: string | Texts }
interface Language { name: string; match: string[] }

const i18n = createI18n({ legacy: false, locale: 'zh-Hant', fallbackLocale: false, messages: {} })
const locale = i18n.global.locale as unknown as { value: string }
let namespaces: string[] = []

export let languages: Record<string, Language> = {}
export const currentLanguage = (): string => locale.value

export function formatNumber(n: number | null | undefined): string {
  return (n ?? 0).toLocaleString(locale.value)
}

/** 有數量時傳 count：文字裡用 {n} 顯示（含千分位），單複數也依它決定。 */
export function t(key: string, params: Record<string, unknown> = {}): string {
  const { count } = params
  return typeof count === 'number'
    ? i18n.global.t(key, { n: formatNumber(count), ...params }, count)
    : i18n.global.t(key, params)
}

export const hasText = (key: string): boolean => i18n.global.te(key)

/** 與 fileatlas/i18n.py 的 match_language 相同。 */
export function matchLanguage(tags: readonly string[], known = languages): string {
  for (const raw of tags) {
    const tag = raw.toLowerCase()
    let best: [number, string] | null = null
    for (const [code, { match }] of Object.entries(known)) {
      for (const m of match) if ((tag === m || tag.startsWith(`${m}-`)) && m.length > (best?.[0] ?? 0)) best = [m.length, code]
    }
    if (best) return best[1]
  }
  return 'en'
}

async function fetchJson<T>(path: string): Promise<T> {
  const res = await fetch(`locales/${path}`)
  if (!res.ok) throw new Error(`HTTP ${res.status}: locales/${path}`)
  return (await res.json()) as T
}

export function useTexts(lang: string, texts: Texts): void {
  (i18n.global.setLocaleMessage as (lang: string, texts: Texts) => void)(lang, texts)
  locale.value = lang
  document.documentElement.lang = lang
}

export async function setLanguage(lang: string): Promise<void> {
  const files = await Promise.all(namespaces.map((ns) => fetchJson<Texts>(`${lang}/${ns}.json`)))
  useTexts(lang, Object.fromEntries(namespaces.map((ns, i) => [ns, files[i]!])))
}

/** 掛載畫面前呼叫。pick 傳回要用的語言。 */
export async function startI18n(ns: string[], pick: () => string | Promise<string>): Promise<void> {
  namespaces = ns
  try {
    languages = await fetchJson('languages.json')
    const wanted = await pick()
    await setLanguage(wanted in languages ? wanted : matchLanguage([wanted]))
  } catch (err) {
    document.body.textContent = `FileAtlas: ${String(err)}` // 還沒有任何語言的文字可用
    throw err
  }
}
