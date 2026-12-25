// 唯讀網頁的語言：記在這個瀏覽器；沒選過就依瀏覽器的語言。（設定 App 的埠每次不同，改由後端記住，見 settings/main.ts）
import { matchLanguage } from './i18n'

const KEY = 'fa.language'

export function pickLanguage(): string {
  try {
    const saved = localStorage.getItem(KEY)
    if (saved) return saved
  } catch {
    /* 私密模式等情況：忽略 */
  }
  return matchLanguage(navigator.languages)
}

export function saveLanguage(lang: string): void {
  try {
    localStorage.setItem(KEY, lang)
  } catch {
    /* 同上：這次仍會套用，只是不會記住 */
  }
}
