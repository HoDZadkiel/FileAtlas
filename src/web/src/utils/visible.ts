// 標題、理由由 agent 填寫，檔名來自磁碟：把控制字元、改變書寫方向與看不見的字元寫成代碼，
// 免得兩個不同的名稱在畫面上看起來一樣。規則與後端 services/shaping.py 的 visible() 相同，改一邊要一起改。

const HIDDEN = /[\p{Cc}\p{Cs}\p{Zl}\p{Zp}\p{Zs}\p{Cf}\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u2800\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufff8\u{e0000}-\u{e0fff}]/u
/** 上面的類別中看得見、或本來就是空白的：一般空格、全形空格、阿拉伯文等的數字與節號標記。 */
const SHOWN = /[ \u3000\u0600-\u0605\u06dd\u070f\u0890\u0891\u08e2\u{110bd}\u{110cd}]/u
const EMOJI_BASE = /[\u00a9\u00ae\u203c\u2049\u2122\u2139\u2190-\u21ff\u2300-\u23ff\u24c2\u25a0-\u27bf\u2900-\u297f\u2b00-\u2bff\u3030\u303d\u3297\u3299\u{1f000}-\u{1faff}]/u
const ZWJ_FIRST = /[\u26d3\u26f9\u2764\u{1f300}-\u{1faff}]/u // emoji 組合（👩‍💻、❤️‍🔥）的前後成員
const ZWJ_NEXT = /[\u2194\u2195\u2640\u2642\u2695\u2696\u2708\u27a1\u2b1b\u2764\u{1f300}-\u{1faff}]/u
/** 會隨 ZWJ／ZWNJ 改變字形的印度系文字：virama 控制前後子音是否合成連字。 */
const VIRAMA = /[\u094d\u09cd\u0a4d\u0acd\u0b4d\u0c4d\u0ccd\u0d3b\u0d3c\u0d4d\u0dca]/u
const SCRIPTS = ['Devanagari', 'Bengali', 'Gurmukhi', 'Gujarati', 'Oriya', 'Telugu', 'Kannada', 'Malayalam', 'Sinhala'].map((s) => new RegExp(`\\p{Script=${s}}`, 'u'))
/** 阿拉伯系文字中會與後一個字母相連的字母：中間加 ZWNJ 才看得出差別。 */
const JOINING = /[\u0626\u0628\u062a-\u062e\u0633-\u063a\u0641-\u0647\u0649-\u064a\u0679-\u067b\u067e-\u0680\u0683-\u0684\u0686-\u0687\u06a4\u06a6\u06a9\u06ad\u06af\u06b1\u06b3\u06bb\u06be\u06c1\u06cc\u06d0]/u
const ARABIC = /[\p{Script=Arabic}\p{Script=Syriac}\p{Script=Thaana}]/u
/** 英格蘭、蘇格蘭、威爾斯的旗幟由看不見的標籤字元組成。 */
const tags = (s: string) => [...s].map((c) => String.fromCodePoint(0xe0000 + c.charCodeAt(0))).join('')
const FLAGS = new RegExp(`(\u{1f3f4}(?:${['gbeng', 'gbsct', 'gbwls'].map(tags).join('|')})\u{e007f})`, 'u')

/** chars[i] 雖然看不見，但在這個位置會改變前後文字的字形：emoji 的組合、波斯文與印度系文字的正常寫法。 */
function shapesText(chars: string[], i: number): boolean {
  const c = chars[i]
  const prev = chars[i - 1] ?? ''
  const after = chars[i + 1] ?? ''
  if (c === '\ufe0f') return EMOJI_BASE.test(prev) || (/^[0-9#*]$/.test(prev) && after === '\u20e3')
  if (c !== '\u200c' && c !== '\u200d') return false
  if (c === '\u200d' && ZWJ_NEXT.test(after)) return ZWJ_FIRST.test(prev === '\ufe0f' ? (chars[i - 2] ?? '') : prev)
  if (VIRAMA.test(prev)) return /\p{Lo}/u.test(after) && SCRIPTS.some((s) => s.test(prev) && s.test(after))
  if (c === '\u200d') return false
  let k = i - 1
  while (k > 0 && /\p{Mn}/u.test(chars[k] ?? '')) k -= 1 // 母音符號不影響字母是否相連
  return JOINING.test(chars[k] ?? '') && /\p{Lo}/u.test(after) && ARABIC.test(after)
}

export function visible(text: string): string {
  if (/^[ -~]*$/.test(text)) return text
  return text.split(FLAGS).map((part, n) => {
    if (n % 2) return part
    const chars = Array.from(part)
    return chars.map((c, i) => (HIDDEN.test(c) && !SHOWN.test(c) && !shapesText(chars, i)
      ? `<U+${c.codePointAt(0)!.toString(16).toUpperCase().padStart(4, '0')}>` : c)).join('')
  }).join('')
}

/** 多行的說明：保留換行，連續的空行只留一行，不能用空行把後面的內容推到畫面外。 */
export function visibleLines(text: string): string {
  return text.split(/\r\n|\r|\n/).map((line) => (line.trim() ? visible(line) : '')).join('\n').replace(/\n{3,}/g, '\n\n').trim()
}
