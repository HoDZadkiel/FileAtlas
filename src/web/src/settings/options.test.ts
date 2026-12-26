// 進階設定：表單轉回來要和設定檔一樣，沒改的不能送出，否則會改寫使用者手動維護的設定。
import { expect, it } from 'vitest'
import { DEFAULTS, changed, emptyRule, fromForm, toForm } from './options'

const CUSTOM = {
  ...DEFAULTS, exclude: ['**/tmp', 'a b'], max_depth: 0, full_cron: '*/30 1 * * *',
  full_policy: { min_interval_hours: 0.5, window: '22:00-06:00' }, sensitive_extra: ['secrets/**'], history_days: 0,
  tag_rules: [{ ext: ['pdf', 'docx'], mime: [], glob: ['**/a, b/**', 'c'], tag: '文件' }], replaceable: [{ ext: [], mime: ['image/*'], glob: [] }],
  delete_threshold: 0.07, remove_confirm_bytes: 1000, read_limit_mib_s: 2.5, case_sensitive: false,
}

it.each([DEFAULTS, CUSTOM])('沒有修改就沒有要送出的項目', (s) => {
  expect(fromForm(toForm(s))).toEqual(s)
  expect(changed(s, fromForm(toForm(s)))).toEqual({})
})

it('只送出改過的項目，取消的送 null', () => {
  const form = toForm(CUSTOM)
  Object.assign(form, { depth: '', full: false, limited: false, exclude: ' **/tmp \n\n' })
  expect(changed(CUSTOM, fromForm(form))).toEqual({
    max_depth: null, full_cron: null, full_policy: { window: null }, exclude: ['**/tmp'],
  })
})

it('按了新增規則但沒有填，不算修改', () => {
  const form = toForm(CUSTOM)
  form.tags.push(emptyRule())
  form.replaceable.push(emptyRule())
  expect(changed(CUSTOM, fromForm(form))).toEqual({})
})
