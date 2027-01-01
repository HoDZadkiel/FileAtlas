// @vitest-environment jsdom
// 確認視窗會突然跳到最上層：不能讓使用者誤按核准，也不能讓永久刪除或已變動的計畫有核准按鈕可按。
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, type App } from 'vue'

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('../api', () => ({ api: { get, post } }))
import ApprovalView from './ApprovalView.vue'

const base = {
  id: 1, title: '移除重複圖片', target: 't', rationale: null as string | null, status: 'pending_approval', notes: null, caller: 'codex', created: null,
  root: 'D:/t', removal: { files: 183, bytes: 1024, unindexed: 0, unindexed_complete: true }, folder_removal: false, permanent: false, permanent_files: 0, problems: [] as string[], service_running: true, index: null as { as_of: string; codes?: string[] } | null,
  ops: [{ seq: 1, op: 'remove', source: 'a.jpg', dest: null, size: 5, permanent: false, replace: false, status: 'pending', error: null }],
}
let app: App
let el: HTMLElement
let detail = base
const click = (text: string) => button(text)!.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 }))
const button = (text: string) => [...el.querySelectorAll('button')].find((b) => b.textContent?.includes(text))

async function mount(plan: typeof base): Promise<void> {
  detail = plan
  get.mockImplementation(async (path: string) => (path === '/approvals' ? { items: [plan] } : detail))
  app = createApp(ApprovalView)
  app.mount(el)
  await vi.advanceTimersByTimeAsync(0)
}
beforeEach(() => {
  vi.useFakeTimers()
  post.mockReset().mockResolvedValue({ ok: true })
  el = document.body.appendChild(document.createElement('div'))
})
afterEach(() => {
  app.unmount()
  el.remove()
  vi.useRealTimers()
})

it('顯示數量，按一次就核准看到的那份，接著顯示執行結果', async () => {
  await mount(base)
  expect(el.textContent).toContain('183')
  expect(document.activeElement?.tagName).toBe('H1') // 打字中按到 Enter 不會核准
  await vi.advanceTimersByTimeAsync(1000)
  click('同意執行')
  detail = { ...base, status: 'approved' }
  await vi.advanceTimersByTimeAsync(0)
  expect(post).toHaveBeenCalledWith('/approvals/1/approve', undefined, { files: 183 })
  expect(button('同意執行')).toBeUndefined()
  detail = { ...base, status: 'succeeded' }
  await vi.advanceTimersByTimeAsync(2000)
  expect(el.textContent).toContain('已完成')
  expect(post).not.toHaveBeenCalledWith('/close')
  await vi.advanceTimersByTimeAsync(5000)
  expect(post).toHaveBeenCalledWith('/close')
})

it('視窗沒有標題列：拒絕後馬上關閉，不必再按一次', async () => {
  await mount(base)
  await vi.advanceTimersByTimeAsync(1000)
  click('拒絕')
  detail = { ...base, status: 'rejected' }
  await vi.advanceTimersByTimeAsync(0)
  expect(post.mock.calls.map((c) => c[0])).toEqual(['/approvals/1/reject', '/close'])
})

it('拒絕失敗時不關閉，使用者才知道計畫還在', async () => {
  await mount(base)
  await vi.advanceTimersByTimeAsync(1000)
  post.mockRejectedValue(new Error('資料庫忙碌'))
  click('拒絕')
  await vi.advanceTimersByTimeAsync(0)
  expect(el.textContent).toContain('資料庫忙碌')
  expect(post).not.toHaveBeenCalledWith('/close')
})

it('拒絕時還有別份計畫：換下一份，不能把它一起關掉', async () => {
  await mount(base)
  const other = { ...base, id: 2, title: '第二份' }
  get.mockImplementation(async (path: string) =>
    path === '/approvals' ? { items: [other] } : path.endsWith('/2') ? other : { ...base, status: 'rejected' })
  await vi.advanceTimersByTimeAsync(1000)
  click('拒絕')
  await vi.advanceTimersByTimeAsync(0)
  expect(el.textContent).toContain('第二份')
  expect(post).not.toHaveBeenCalledWith('/close')
})

it('讀不到計畫時也關得掉', async () => {
  get.mockRejectedValue(new Error('讀取失敗'))
  app = createApp(ApprovalView)
  app.mount(el)
  await vi.advanceTimersByTimeAsync(0)
  click('關閉')
  expect(post).toHaveBeenCalledWith('/close')
})

it('永久刪除可以不拒絕就關閉：之後還要用指令核准', async () => {
  await mount({ ...base, permanent: true, permanent_files: 3 })
  click('關閉')
  await vi.advanceTimersByTimeAsync(0)
  expect(post.mock.calls.map((c) => c[0])).toEqual(['/close'])
})

it('永久刪除沒有核准按鈕，只給指令', async () => {
  await mount({ ...base, permanent: true, permanent_files: 3 })
  expect(button('同意執行')).toBeUndefined()
  expect(el.textContent).toContain('fileatlas plan approve 1')
})

it('檔案已變動時不能核准，但可以拒絕', async () => {
  await mount({ ...base, problems: ['#1 檔案已變更：a.jpg'] })
  expect(button('同意執行')!.disabled).toBe(true)
  await vi.advanceTimersByTimeAsync(1000)
  expect(button('同意執行')!.disabled).toBe(true)
  expect(button('拒絕')!.disabled).toBe(false)
})

it('鍵盤觸發的按鈕不會直接核准（正在別處打字的 Enter），勾選後才可以', async () => {
  await mount(base)
  await vi.advanceTimersByTimeAsync(1000)
  button('同意執行')!.click() // detail 為 0，與 Enter、空白鍵相同
  button('同意執行')!.click()
  await vi.advanceTimersByTimeAsync(0)
  expect(post).not.toHaveBeenCalled()
  const box = el.querySelector<HTMLInputElement>('input[type="checkbox"]')!
  expect(document.activeElement).toBe(box)
  box.click()
  await vi.advanceTimersByTimeAsync(0)
  button('同意執行')!.click()
  await vi.advanceTimersByTimeAsync(0)
  expect(post).toHaveBeenCalledWith('/approvals/1/approve', undefined, { files: 183 })
})

it('視窗剛出現時按鈕不能按：原本要點別處的那一下不算', async () => {
  await mount(base)
  expect(button('同意執行')!.disabled).toBe(true)
  await vi.advanceTimersByTimeAsync(1000)
  expect(button('同意執行')!.disabled).toBe(false)
})

it('執行失敗時不自動關閉，使用者才看得到原因', async () => {
  await mount({ ...base, status: 'failed' })
  await vi.advanceTimersByTimeAsync(20_000)
  expect(post).not.toHaveBeenCalled()
})

it('系統算的警告與摘要排在 agent 的文字前面：再長的說明也推不走', async () => {
  await mount({ ...base, title: '建立資料夾', rationale: '不會移除檔案。' })
  const text = el.textContent!
  expect(text.indexOf('183 個檔案移入隔離區')).toBeGreaterThan(0)
  expect(text.indexOf('183 個檔案移入隔離區')).toBeLessThan(text.indexOf('建立資料夾'))
  expect(el.querySelector('.approve-summary')!.textContent).toContain('移除（入隔離區） 1')
  expect(el.querySelector('.approve-note-text')!.textContent).toContain('建立資料夾') // 標題也是 agent 寫的，一起限制高度
})

it('來源與目的地分開顯示：箭頭是獨立的元素，名稱中看不出來的空白與字元都有標示', async () => {
  await mount({ ...base, ops: [{ ...base.ops[0]!, op: 'move', source: 'a → b.pdf', dest: ' Reports/גיבוי/2024' as unknown as null }] })
  const cell = el.querySelector('td.primary')!
  expect([...cell.children].map((x) => [x.className, x.textContent])).toEqual([['path', 'a → b.pdf'], ['arrow', '→'], ['path', '<U+0020>Reports/גיבוי/2024']])
  expect(cell.querySelector('bdi')!.textContent).toBe('גיבוי')
})

it('換成另一份計畫時從最上面開始看：警告不能留在畫面外', async () => {
  await mount(base)
  const other = { ...base, id: 2, title: '第二份' }
  get.mockImplementation(async (path: string) => (path === '/approvals' ? { items: [base, other] } : path.endsWith('/2') ? other : base))
  await vi.advanceTimersByTimeAsync(2000)
  const boxes = ['.approve-page', '.approve-ops', '.approve-note-text'].map((s) => el.querySelector(s)!)
  for (const box of boxes) box.scrollTop = 300
  await vi.advanceTimersByTimeAsync(2000)
  expect(boxes.map((b) => b.scrollTop)).toEqual([300, 300, 300]) // 同一份計畫只是更新內容，不能跳走
  expect(el.querySelector('.approve-others')!.textContent).toContain('第二份')
  click('第二份')
  await vi.advanceTimersByTimeAsync(0)
  expect(el.querySelector('.approve-note-text')!.textContent).toContain('第二份')
  expect(boxes.map((b) => b.scrollTop)).toEqual([0, 0, 0])
})

it('移除資料夾時說明沒有索引的內容也會一起移動，只移除檔案時不說', async () => {
  await mount({ ...base, folder_removal: true })
  expect(el.textContent).toContain('沒有被索引')
  app.unmount()
  await mount(base)
  expect(el.textContent).not.toContain('沒有被索引')
})

it('寫出找到幾個沒有索引的檔案；沒有數完時不能讓人以為是全部', async () => {
  const removal = { ...base.removal, unindexed: 7 }
  await mount({ ...base, folder_removal: true, removal })
  expect(el.textContent).toContain('目前找到 7 個')
  app.unmount()
  await mount({ ...base, folder_removal: true, removal: { ...removal, unindexed_complete: false } })
  expect(el.textContent).toContain('至少有 7 個')
})

it('索引過期時先提醒清單可能少了較新的檔案；決定之後就不再顯示', async () => {
  await mount({ ...base, index: { as_of: '2026-12-28T19:00:00+00:00', codes: ['overdue'] } })
  expect(el.textContent).toContain('已經錯過預定的更新')
  await vi.advanceTimersByTimeAsync(1000)
  expect(button('同意執行')!.disabled).toBe(false) // 只是提醒，由使用者決定
  detail = { ...base, status: 'approved' }
  await vi.advanceTimersByTimeAsync(2000)
  expect(el.textContent).not.toContain('已經錯過預定的更新')
})
