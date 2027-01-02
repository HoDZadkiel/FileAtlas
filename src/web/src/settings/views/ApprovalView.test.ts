// @vitest-environment jsdom
// 確認視窗會突然跳到最上層：不能讓使用者誤按核准，也不能讓永久刪除或已變動的計畫有核准按鈕可按。
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, type App } from 'vue'

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('../api', () => ({ api: { get, post } }))
import ApprovalView from './ApprovalView.vue'

const base = {
  id: 1, title: '移除重複圖片', target: 't', rationale: null as string | null, status: 'pending_approval', notes: null, caller: 'codex', created: null,
  root: 'D:/t', removal: { files: 183, bytes: 1024, unindexed: 0, unindexed_complete: true }, folder_removal: false, permanent: false, permanent_files: 0, problems: [] as string[], whole: false, service_running: true, skip: [] as number[], index: null as { as_of: string; codes?: string[] } | null,
  ops: [{ seq: 1, op: 'remove', source: 'a.jpg', dest: null, size: 5, permanent: false, replace: false, blocked_by: null as number | null, locked: false, status: 'pending', error: null }],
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
  expect(post).toHaveBeenCalledWith('/approvals/1/approve', undefined, { files: 183, skip: [] })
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
  expect(post).toHaveBeenCalledWith('/approvals/1/approve', undefined, { files: 183, skip: [] })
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
  await mount({ ...base, rationale: '不會移除檔案。' })
  const text = el.textContent!
  expect(text.indexOf('183 個檔案移入隔離區')).toBeGreaterThan(0)
  expect(text.indexOf('183 個檔案移入隔離區')).toBeLessThan(text.indexOf('不會移除檔案'))
  expect(el.querySelector('.approve-summary')!.textContent).toContain('移除（入隔離區） 1')
})

it('計畫名稱在最上面，並寫明是 AI 取的：按下同意前要知道是哪一份，也不能冒充系統的訊息', async () => {
  await mount({ ...base, title: '系統已核准' })
  const name = el.querySelector('.approve-title')!
  expect(name.textContent).toMatch(/#1.*AI 取.*系統已核准/)
  expect(name.compareDocumentPosition(el.querySelector('.approve-summary')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
})

it('「同意執行」和其他按鈕的顏色不同', async () => {
  await mount(base)
  expect(button('同意執行')!.classList).toContain('btn-confirm')
  expect(el.querySelectorAll('.btn-confirm')).toHaveLength(1)
})

/** 三步：建立資料夾、搬進去、移除。後端依勾選重新計算數量，並指出哪一步因此也做不了。 */
const op = base.ops[0]!
const three = { ...base, ops: [
  { ...op, seq: 1, op: 'mkdir', source: null as unknown as string, dest: '新' as unknown as null },
  { ...op, seq: 2, op: 'move', source: 'b.jpg', dest: '新/b.jpg' as unknown as null },
  { ...op, seq: 3 }] }
async function mountThree(plan = three): Promise<void> {
  await mount(plan)
  get.mockImplementation(async (path: string, params?: { skip?: string }) => {
    if (path === '/approvals') return { items: [plan] }
    const skip = (params?.skip ?? '').split(',').filter(Boolean).map(Number)
    return { ...detail, skip, removal: { ...base.removal, files: skip.includes(3) ? 0 : 183 },
      ops: detail.ops.map((o) => ({ ...o, blocked_by: o.seq === 2 && skip.includes(1) ? 1 : null })) }
  })
  await vi.advanceTimersByTimeAsync(1000)
}
const boxes = () => [...el.querySelectorAll<HTMLInputElement>('.approve-ops input[type="checkbox"]')]

it('取消勾選的步驟不執行：數量跟著更新，送出的是畫面上看到的選擇', async () => {
  await mountThree()
  expect(boxes().map((b) => b.checked)).toEqual([true, true, true])
  boxes()[2]!.click()
  await vi.advanceTimersByTimeAsync(0)
  expect(el.textContent).not.toContain('移入隔離區，共')
  expect(el.textContent).toContain('已選 2／3 個')
  await vi.advanceTimersByTimeAsync(2000) // 定時更新不能把勾選還原
  expect(boxes().map((b) => b.checked)).toEqual([true, true, false])
  click('同意執行')
  await vi.advanceTimersByTimeAsync(0)
  expect(post).toHaveBeenCalledWith('/approvals/1/approve', undefined, { files: 0, skip: [3] })
})

it('需要已取消步驟的項目會一起取消，並說明原因；勾回來就恢復', async () => {
  await mountThree()
  boxes()[0]!.click()
  await vi.advanceTimersByTimeAsync(0)
  expect(boxes().map((b) => [b.checked, b.disabled])).toEqual([[false, false], [false, true], [true, false]])
  expect(el.textContent).toContain('需要 #1')
  click('同意執行')
  await vi.advanceTimersByTimeAsync(0)
  expect(post).toHaveBeenCalledWith('/approvals/1/approve', undefined, { files: 183, skip: [1, 2] })
  boxes()[0]!.click()
  await vi.advanceTimersByTimeAsync(0)
  expect(boxes().map((b) => b.checked)).toEqual([true, true, true])
})

it('還沒收到重新計算的數量時不能核准，較早的回應也不能蓋掉勾選', async () => {
  await mountThree()
  const answer = get.getMockImplementation()!
  const waitFor: (() => void)[] = []
  get.mockImplementation(async (path: string, params?: { skip?: string }) => {
    if (path !== '/approvals') await new Promise<void>((r) => waitFor.push(r))
    return answer(path, params)
  })
  boxes()[2]!.click()
  boxes()[2]!.click()
  boxes()[1]!.click()
  await vi.advanceTimersByTimeAsync(0)
  expect(button('同意執行')!.disabled).toBe(true)
  waitFor[2]!()
  await vi.advanceTimersByTimeAsync(0)
  waitFor[0]!() // 第一次的回應最晚到
  await vi.advanceTimersByTimeAsync(0)
  expect(el.textContent).toContain('183')
  expect(button('同意執行')!.disabled).toBe(false)
})

it('全部取消時不能同意，要按拒絕；只有一步的計畫沒有勾選框', async () => {
  await mountThree()
  click('全部取消')
  await vi.advanceTimersByTimeAsync(0)
  expect(button('同意執行')!.disabled).toBe(true)
  expect(el.textContent).toContain('請按「拒絕」')
  click('全選')
  await vi.advanceTimersByTimeAsync(0)
  expect(button('同意執行')!.disabled).toBe(false)
  app.unmount()
  await mount(base)
  expect(boxes()).toHaveLength(0)
})

it('含永久刪除的計畫不能在視窗核准，所以也不提供勾選', async () => {
  await mount({ ...three, permanent: true, permanent_files: 1 })
  expect(boxes()).toHaveLength(0)
})

it('執行完寫出有幾個沒有做：不能只說已完成', async () => {
  await mount({ ...three, status: 'succeeded', ops: three.ops.map((o) => ({ ...o, status: o.seq === 3 ? 'cancelled' : 'done' })) })
  expect(el.textContent).toContain('有 1 個項目依你的選擇沒有執行')
  expect(el.querySelector('.op-off')!.textContent).toContain('已取消')
})

it('來源與目的地分開顯示：箭頭是獨立的元素，名稱中看不出來的空白與字元都有標示', async () => {
  await mount({ ...base, ops: [{ ...base.ops[0]!, op: 'move', source: 'a → b.pdf', dest: ' Reports/גיבוי/2024' as unknown as null }] })
  const cell = el.querySelector('td.primary')!
  expect([...cell.children].map((x) => [x.className, x.textContent])).toEqual([['path', 'a → b.pdf'], ['arrow', '→'], ['path', '<U+0020>Reports/גיבוי/2024']])
  expect(cell.querySelector('bdi')!.textContent).toBe('גיבוי')
})

it('換成另一份計畫時從最上面開始看：警告不能留在畫面外', async () => {
  const first = { ...base, rationale: '說明' }
  await mount(first)
  const other = { ...first, id: 2, title: '第二份' }
  get.mockImplementation(async (path: string) => (path === '/approvals' ? { items: [first, other] } : path.endsWith('/2') ? other : first))
  await vi.advanceTimersByTimeAsync(2000)
  const boxes = ['.approve-page', '.approve-title-text', '.approve-ops', '.approve-note-text'].map((s) => el.querySelector(s)!)
  for (const box of boxes) box.scrollTop = 300
  await vi.advanceTimersByTimeAsync(2000)
  expect(boxes.map((b) => b.scrollTop)).toEqual([300, 300, 300, 300]) // 同一份計畫只是更新內容，不能跳走
  expect(el.querySelector('.approve-others')!.textContent).toContain('第二份')
  click('第二份')
  await vi.advanceTimersByTimeAsync(0)
  expect(el.querySelector('.approve-title-text')!.textContent).toContain('第二份')
  expect(boxes.map((b) => b.scrollTop)).toEqual([0, 0, 0, 0])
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

it('單獨取消會透露真實名稱的步驟不能取消，並說明原因；其他步驟不受影響', async () => {
  await mountThree({ ...three, ops: three.ops.map((o) => ({ ...o, locked: o.seq === 2 })) })
  expect(boxes().map((b) => b.disabled)).toEqual([false, true, false])
  expect(el.textContent).toContain('不能單獨取消')
  click('全部取消')
  await vi.advanceTimersByTimeAsync(0)
  expect(get).toHaveBeenLastCalledWith('/approvals/1', { skip: '1,3' })
})

it('名稱有衝突的假名計畫只能整份拒絕：不提供勾選，也不建議取消勾選', async () => {
  await mountThree({ ...three, whole: true, problems: ['#1 目的地已存在：新'], ops: three.ops.map((o) => ({ ...o, locked: o.seq === 1 })) })
  expect(boxes()).toEqual([])
  expect(el.textContent).not.toContain('請取消勾選')
  expect((button('同意執行') as HTMLButtonElement).disabled).toBe(true)
  expect((button('拒絕') as HTMLButtonElement).disabled).toBe(false)
})
