import { describe, expect, it } from 'vitest'
import { describeCron, parseCron, suggestName, toCron } from './schedule'

describe('掃描排程', () => {
  it('開啟再儲存不會改變排程，看不懂的寫法也原樣保留', () => {
    for (const c of ['0 3 * * *', '30 23 * * sun', '*/15 * * * *', '0 3 1 * *', '0 3 * * 0', '0 3 * * mon-fri', '99 3 * * *']) {
      expect(toCron(parseCron(c))).toBe(c)
    }
  })

  it('數字的星期不翻譯：後端的 0 是星期一，翻成星期日就錯了', () => {
    expect(describeCron('0 3 * * 0')).toBe('0 3 * * 0')
    expect(describeCron('5 3 * * sun')).toBe('每星期日 03:05')
    expect(describeCron('0 3 * * *')).toBe('每天 03:00')
  })
})

describe('建議的名稱', () => {
  it('只含後端允許的字元，而且不和既有的重複', () => {
    expect(suggestName('D:\\My Files\\', [])).toBe('My-Files')
    expect(suggestName('/srv/照片', ['folder'])).toBe('folder-2')
    expect(suggestName('D:\\', [])).toBe('D')
  })
})
