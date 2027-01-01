// 檔名與 agent 寫的文字可能混入看不見的字元：畫面上看起來一樣、實際不同，看的人會同意錯的東西。
import { expect, it } from 'vitest'
import shared from '../../../tests/data/visible_cases.json'
import { visible, visibleLines } from './visible'

// 後端的 tests/unit/test_visible.py 用同一份案例：同一個名稱在 CLI、確認視窗與網頁要顯示成一樣
for (const { why, prose, cases } of shared) {
  it(why, () => {
    for (const [text, shown] of cases) {
      expect(visible(text!, prose)).toBe(shown)
      expect(visible(shown!, prose)).toBe(shown) // 後端處理過的再處理一次，結果不變
    }
  })
}

it('照原樣顯示的 ZWJ 都在 Unicode 列出的 emoji 組合裡', () => {
  // 用 new RegExp：v 旗標的字面值要 es2024，專案的目標是 es2022
  const listed = new RegExp('^\\p{RGI_Emoji_ZWJ_Sequence}$', 'v')
  const emoji = Array.from({ length: 0x1fb00 }, (_, c) => String.fromCodePoint(c)).filter((c) => /\p{Emoji}/u.test(c) && !/\p{Emoji_Component}/u.test(c))
  const parts = emoji.flatMap((c) => [c, `${c}\ufe0f`])
  for (const a of ['👩', '👨🏽', '🧑', '❤\ufe0f', '🏳\ufe0f', '🏴', '🐦', '😀'])
    for (const b of parts) {
      const s = `${a}\u200d${b}`
      if (visible(s) === s) expect(s).toMatch(listed)
    }
})

it('改變書寫方向、零寬與控制字元顯示成代碼，兩個不同的名稱看起來才會不同', () => {
  expect(visible('報告\u202Egpj.exe')).toBe('報告<U+202E>gpj.exe')
  for (const c of '\u0000\u0007\n\u0085\u2028\u061C\u200B\u200C\u200D\u200E\u200F\u2060\u2066\uFEFF\u00AD\u034F\u115F\u3164\uFFA0\uFE0F\u{E0041}')
    expect(visible(`a${c}b`)).toBe(`a<U+${c.codePointAt(0)!.toString(16).toUpperCase().padStart(4, '0')}>b`)
})

it('一般的多語文字與 emoji 組合照原樣顯示', () => {
  for (const s of ['計畫 2026（最終）.pdf', 'カ\u3099', 'नमस्ते', 'क्\u200Dष', 'می\u200Cخواهم', 'שלום', '👨\u200D👩\u200D👧', '👩🏽\u200D💻', '❤\uFE0F', '🏳\uFE0F\u200D🌈', '1\uFE0F\u20E3', '🇹🇼',
    '🏴\u{E0067}\u{E0062}\u{E0073}\u{E0063}\u{E0074}\u{E007F}']) expect(visible(s)).toBe(s)
})

it('理由保留換行，但連續的空行壓成一行：不能用空行把後面的內容推走', () => {
  expect(visibleLines(`建立資料夾${'\n'.repeat(1900)}.`)).toBe('建立資料夾\n\n.')
  expect(visibleLines('步驟：\n  - 甲  乙')).toBe('步驟：\n  - 甲  乙')
  expect(visibleLines('\r\n一\r\n \u3000\t\n\n二\u202E\n')).toBe('一\n\n二<U+202E>')
})
