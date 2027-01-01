// @vitest-environment jsdom
// 希伯來文、阿拉伯文與數字相鄰時，整段一起排版會讓「גיבוי/2024」與「2024/גיבוי」畫成一樣：看的人分不出是哪個資料夾。
import { expect, it } from 'vitest'
import { createApp } from 'vue'
import NameText from './NameText.vue'

/** 依畫面的規則還原成由左到右的順序：外層由左到右，每個 bdi 是自己獨立的一段。 */
function parts(text: string): string[] {
  const el = document.createElement('div')
  const app = createApp(NameText, { text })
  app.mount(el)
  const out = [...el.childNodes].filter((n) => n.textContent).map((n) => (n.nodeName === 'BDI' ? `[${(n as HTMLElement).dir}:${n.textContent}]` : n.textContent!))
  app.unmount()
  return out
}

it('由右至左的文字各自隔離，斜線與數字留在外面，順序不會互換', () => {
  expect(parts('גיבוי/2024')).toEqual(['[rtl:גיבוי]', '/2024'])
  expect(parts('2024/גיבוי')).toEqual(['2024/', '[rtl:גיבוי]'])
  expect(parts('ملفات/صور')).toEqual(['[rtl:ملفات]', '/', '[rtl:صور]'])
  expect(parts('גיבוי 2024')).not.toEqual(parts('2024 גיבוי'))
})

it('同一段文字中的空格與零寬字元不拆開，波斯文的字形才不會改變', () => {
  expect(parts('می\u200cخواهم این.txt')).toEqual(['[rtl:می\u200cخواهم این]', '.txt'])
})

it('其他文字不加任何元素；看不出來的空白與字元寫成代碼', () => {
  expect(parts('照片/作品　第1巻/👩\u200d💻.png')).toEqual(['照片/作品　第1巻/👩\u200d💻.png'])
  expect(parts('A  B/x\u202e ')).toEqual(['A <U+0020>B/x<U+202E><U+0020>'])
})
