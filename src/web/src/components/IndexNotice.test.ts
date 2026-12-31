// @vitest-environment jsdom
// 過期警告（D62）：後端只給代碼與時間，文字與語氣由畫面決定；沒有狀況時不能占位置。
import { afterEach, expect, it } from 'vitest'
import { createApp, h, type App } from 'vue'
import type { IndexInfo } from '@/api/types'
import IndexNotice from './IndexNotice.vue'

let app: App
const show = (index: IndexInfo | null): HTMLElement => {
  const el = document.createElement('div')
  app = createApp({ render: () => h(IndexNotice, { index }) })
  app.mount(el)
  return el
}
afterEach(() => app.unmount())
const as_of = '2026-12-28T19:00:00+00:00'

it('沒有狀況、還沒有資料或不認得的代碼時不顯示', () => {
  for (const index of [null, { as_of }, { as_of, codes: [] }, { as_of, codes: ['future_code'] }]) {
    expect(show(index).querySelector('.alert')).toBeNull()
  }
})

it('過期時寫出資料時間與更新的方法', () => {
  const el = show({ as_of, codes: ['overdue', 'deletions_pending'] })
  expect(el.querySelector('.alert-warning')?.getAttribute('role')).toBe('status')
  expect(el.textContent).toMatch(/2026-12-2\d \d\d:00 的資料，已經錯過預定的更新/)
  expect(el.textContent).toContain('大量檔案不見')
  expect(el.textContent).toContain('立即掃描')
})

it('會自己好的狀況用一般提示，不叫使用者重新掃描', () => {
  const el = show({ as_of, codes: ['scan_running', 'content_pending'] })
  expect(el.querySelector('.alert-info')).not.toBeNull()
  expect(el.textContent).not.toContain('立即掃描')
})

it('從來沒有成功掃描過：不顯示空的時間', () => {
  const el = show({ as_of: null, codes: ['scan_failed', 'never_scanned'] })
  expect(el.textContent).toContain('還沒有完整的資料')
  expect(el.textContent).not.toContain('—')
  expect(el.querySelectorAll('.stack-sm span')).toHaveLength(2)
})
