import { expect, it } from 'vitest'
import { fileType } from './filetype'

it('大小寫與有沒有句點不影響分類', () => {
  expect([fileType('JPG'), fileType('.jpg'), fileType('jpg')]).toEqual(['image', 'image', 'image'])
})

it('沒有副檔名或不認得的歸到其他，不猜類型', () => {
  expect([fileType(null), fileType(undefined), fileType(''), fileType('qqq'), fileType('constructor')]).toEqual(Array(5).fill('other'))
})
