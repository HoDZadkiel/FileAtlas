// 標題、理由由 agent 填寫，檔名來自磁碟：把控制字元、改變書寫方向與看不見的字元寫成代碼，
// 免得兩個不同的名稱在畫面上看起來一樣。規則與後端 services/shaping.py 的 visible() 相同，改一邊要一起改。

const HIDDEN = /[\p{Cc}\p{Cs}\p{Zl}\p{Zp}\p{Zs}\p{Cf}\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u2800\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufff8\u{e0000}-\u{e0fff}]/u
/** 上面的類別中看得見、或本來就是空白的：一般空格、全形空格、阿拉伯文等的數字與節號標記。 */
const SHOWN = /[ \u3000\u0600-\u0605\u06dd\u070f\u0890\u0891\u08e2\u{110bd}\u{110cd}]/u
/** 加上 U+FE0F 才從文字變成 emoji 的字元，其他字元加了沒有差別（資料來源見 shaping.py）。 */
const TEXT_EMOJI = '©®‼⁉™ℹ↔-↙↩↪⌨⏏⏭-⏯⏱⏲⏸-⏺Ⓜ▪▫▶◀◻◼☀-☄☎☑☘☝☠☢☣☦☪☮☯☸-☺♀♂♟♠♣♥♦♨♻♾⚒⚔-⚗⚙⚛⚜⚠⚧⚰⚱'
  + '⛈⛏⛑⛓⛩⛰⛱⛴⛷-⛹✂✈✉✌✍✏✒✔✖✝✡✳✴❄❇❣❤➡⤴⤵⬅-⬇〰〽㊗㊙🅰🅱🅾🅿🈂🈷🌡🌤-🌬🌶🍽🎖🎗🎙-🎛🎞🎟🏋-🏎🏔-🏟🏳🏵🏷🐿👁📽🕉🕊🕯🕰🕳-🕹🖇🖊-🖍🖐🖥🖨🖱🖲🖼🗂-🗄🗑-🗓🗜-🗞🗡🗣🗨🗯🗳🗺🛋🛍-🛏🛠-🛥🛩🛰🛳'
/** 有自己圖形的 emoji 組合；其他位置的 ZWJ 看不出來。~ 是 U+200D、V 是 U+FE0F、T 是膚色。 */
const ZWJ_SEQUENCES = [
  '[🧑👨👩]T?~(?:[⚕⚖✈]V|[🌾🍳🍼🎓🎤🎨🏫🏭💻💼🔧🔬🚀🚒🦯🦼🦽])|🧑T?~[🎄🩰]',
  '(?:[🏄🏊👮👯👰👱👳👷💁💂💆💇🙅🙆🙇🙋🙍🙎🚣🚴🚵🤦🤵🤷🤸🤹🤼🤽🤾🦸🦹🧍🧏🧔🧖-🧝]T?|[⛹🏋🏌🕵][VT]|[🧞🧟])~[♀♂]V',
  '[🏃🚶🧎]T?~(?:[♀♂]V(?:~➡V)?|➡V)',
  '(?:👨~(?:[👨👩]~)?|👩~(?:👩~)?)(?:👧(?:~[👧👦])?|👦(?:~👦)?)|🧑~(?:🧑~)?🧒(?:~🧒)?',
  '👨~❤V~(?:💋~)?👨|👩~❤V~(?:💋~)?[👨👩]|👨T~❤V~(?:💋~)?👨T|👩T~❤V~(?:💋~)?[👨👩]T|🧑(T)~❤V~(?:💋~)?🧑(?!\\1)T',
  '🧑~🤝~🧑|🧑T~🤝~🧑T|👨(T)~🤝~👨(?!\\2)T|👩(T)~🤝~[👨👩](?!\\3)T|🫱(T)~🫲(?!\\4)T',
  '⛓V~💥|❤V~[🔥🩹]|🍄~🟫|🍋~🟩|🏳V~(?:⚧V|🌈)|🏴~☠V|[🐈🐦]~⬛|🐕~🦺|🐦~🔥|🐻~❄V|👁V~🗨V|😮~💨|😵~💫|😶~🌫V|🙂~[↔↕]V',
]
const TONE = '[\u{1f3fb}-\u{1f3ff}]'
/** 會隨 ZWJ／ZWNJ 改變字形的印度系文字：virama 控制前後子音是否合成連字。 */
const VIRAMA = /[\u094d\u09cd\u0a4d\u0acd\u0b4d\u0c4d\u0ccd\u0d3b\u0d3c\u0d4d\u0dca]/u
const SCRIPTS = ['Devanagari', 'Bengali', 'Gurmukhi', 'Gujarati', 'Oriya', 'Telugu', 'Kannada', 'Malayalam', 'Sinhala'].map((s) => new RegExp(`\\p{Script=${s}}`, 'u'))
/** 阿拉伯系文字中會與後一個字母相連的字母：中間加 ZWNJ 才看得出差別。 */
const JOINING = /[\u0626\u0628\u062a-\u062e\u0633-\u063a\u0641-\u0647\u0649-\u064a\u0679-\u067b\u067e-\u0680\u0683-\u0684\u0686-\u0687\u06a4\u06a6\u06a9\u06ad\u06af\u06b1\u06b3\u06bb\u06be\u06c1\u06cc\u06d0]/u
const ARABIC = /[\p{Script=Arabic}\p{Script=Syriac}\p{Script=Thaana}]/u
/** 英格蘭、蘇格蘭、威爾斯的旗幟由看不見的標籤字元組成。 */
const FLAGS = ['gbeng', 'gbsct', 'gbwls'].map((s) => `\u{1f3f4}${[...s].map((c) => String.fromCodePoint(0xe0000 + c.charCodeAt(0))).join('')}\u{e007f}`)
const COMBINED = new RegExp([
  ...ZWJ_SEQUENCES.map((q) => q.replaceAll('[VT]', '(?:V|T)').replaceAll('V', '\ufe0f').replaceAll('T', TONE).replaceAll('~', '\u200d')),
  ...FLAGS,
].join('|'), 'gu')
const EMOJI_VS = new RegExp(`(?:[${TEXT_EMOJI}]\ufe0f(?!${TONE})|[0-9#*]\ufe0f\u20e3)`, 'gu')
/** 名稱中看不出來的一般空格與全形空格：每一段的開頭與結尾，以及連續空白的第二個起。 */
const BLANKS = /(?:^|(?<=[/\\]))[ \u3000]+|[ \u3000]+(?=[/\\]|$)|(?<=[ \u3000])[ \u3000]+/gu

/** 符合的部分在 text 中的位置（UTF-16 索引）。 */
function spans(text: string, ...patterns: RegExp[]): Set<number> {
  const out = new Set<number>()
  for (const p of patterns) for (const m of text.matchAll(p)) for (let i = 0; i < m[0].length; i += 1) out.add(m.index + i)
  return out
}

/** chars[i] 雖然看不見，但在這個位置會改變前後文字的字形：波斯文與印度系文字的正常寫法。 */
function shapesText(chars: string[], i: number): boolean {
  const c = chars[i]
  const prev = chars[i - 1] ?? ''
  const after = chars[i + 1] ?? ''
  if (c !== '\u200c' && c !== '\u200d') return false
  if (VIRAMA.test(prev)) return /\p{Lo}/u.test(after) && SCRIPTS.some((s) => s.test(prev) && s.test(after))
  if (c === '\u200d') return false
  let k = i - 1
  while (k > 0 && /\p{Mn}/u.test(chars[k] ?? '')) k -= 1 // 母音符號不影響字母是否相連
  return JOINING.test(chars[k] ?? '') && /\p{Lo}/u.test(after) && ARABIC.test(after)
}

/** 名稱與路徑用預設值；prose（標題、理由、錯誤訊息）不處理空白：縮排與「A / B」是正常寫法。 */
export function visible(text: string, prose = false): string {
  const plain = /^[ -~]*$/.test(text)
  const shown = plain ? new Set<number>() : spans(text, COMBINED, EMOJI_VS)
  const blank = prose ? new Set<number>() : spans(text, BLANKS)
  if (plain && !blank.size) return text
  const chars = Array.from(text)
  let at = 0
  return chars.map((c, i) => {
    const here = at
    at += c.length
    return blank.has(here) || (HIDDEN.test(c) && !SHOWN.test(c) && !shown.has(here) && !shapesText(chars, i))
      ? `<U+${c.codePointAt(0)!.toString(16).toUpperCase().padStart(4, '0')}>` : c
  }).join('')
}

/** 多行的說明：保留換行，連續的空行只留一行，不能用空行把後面的內容推到畫面外。 */
export function visibleLines(text: string): string {
  return text.split(/\r\n|\r|\n/).map((line) => (line.trim() ? visible(line, true) : '')).join('\n').replace(/\n{3,}/g, '\n\n').trim()
}
