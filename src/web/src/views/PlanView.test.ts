// @vitest-environment jsdom
// 使用者可能只在網頁看完整的操作清單，再到 CLI 核准：偽裝過的名稱在這裡就要看得出來。
// @ts-expect-error 網頁的 tsconfig 沒有 node 型別；測試在 Node 執行
import { readFileSync } from 'node:fs'
import { afterEach, expect, it, vi } from 'vitest'
import { createApp } from 'vue'

const { get } = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/api/client', async (real) => ({ ...(await real<object>()), api: { get } }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: { id: '1' } }) }))
import { useTexts } from '@/i18n'
import PlanView from './PlanView.vue'

it('標題、理由、來源、目的地與錯誤中看不見的字元都顯示成代碼', async () => {
  get.mockResolvedValue({
    plan_id: 1, status: 'failed', title: '整理\u202E甲', rationale: `一\u200B${'\n'.repeat(500)}二`, mode: 'organize', created: '', next_step: '',
    ops: [{ seq: 1, op: 'rename', status: 'failed', source: 'a\u200E.txt', dest: 'b\u202Etxt.exe', error: '找不到 a\u2066' }],
  })
  const el = document.createElement('div')
  const app = createApp(PlanView)
  app.component('RouterLink', { template: '<a><slot /></a>' })
  app.mount(el)
  await vi.waitFor(() => expect(el.textContent).toContain('整理<U+202E>甲'))
  for (const s of ['一<U+200B>\n\n二', 'a<U+200E>.txt', 'b<U+202E>txt.exe', '找不到 a<U+2066>']) expect(el.textContent).toContain(s)
  app.unmount()
})

it('只差在空白或左右順序的路徑看得出不同', async () => {
  get.mockResolvedValue({
    plan_id: 1, status: 'pending_approval', title: '照片 / 影片', rationale: '', mode: 'organize', created: '', next_step: '',
    ops: [{ seq: 1, op: 'move', status: 'pending', source: 'Contracts  2025/a.pdf', dest: 'גיבוי/2024 /a.pdf' }],
  })
  const el = document.createElement('div')
  const app = createApp(PlanView)
  app.component('RouterLink', { template: '<a><slot /></a>' })
  app.mount(el)
  await vi.waitFor(() => expect(el.textContent).toContain('照片 / 影片'))
  expect([...el.querySelectorAll('td .path')].map((x) => x.textContent)).toEqual(['Contracts <U+0020>2025/a.pdf', 'גיבוי/2024<U+0020>/a.pdf'])
  expect(el.querySelector('td bdi')!.textContent).toBe('גיבוי')
  app.unmount()
})

const load = (lang: string) => useTexts(lang, Object.fromEntries(['common', 'ui'].map((ns) => [ns, JSON.parse(readFileSync(`../fileatlas/locales/${lang}/${ns}.json`, 'utf-8'))])))
afterEach(() => load('zh-Hant'))

async function nextCard(plan: object): Promise<string> {
  get.mockResolvedValue({ plan_id: 7, title: 'x', rationale: '', mode: 'full', created: '', next_step: '給 agent 的說明', ops: [{ seq: 1, op: 'move', status: 'pending', source: 'a', dest: 'b' }], ...plan })
  const el = document.createElement('div')
  const app = createApp(PlanView)
  app.component('RouterLink', { template: '<a><slot /></a>' })
  app.mount(el)
  await vi.waitFor(() => expect(el.querySelector('[aria-labelledby=h-next]')).toBeTruthy())
  const text = el.querySelector('[aria-labelledby=h-next]')!.textContent!
  app.unmount()
  return text
}

it('下一步的說明跟著介面語言，不顯示後端給 agent 的繁體中文', async () => {
  load('en')
  for (const status of ['suggested', 'pending_approval', 'approved', 'succeeded']) {
    expect(await nextCard({ status }), status).not.toMatch(/[\u4e00-\u9fff]/)
  }
  expect(await nextCard({ status: 'pending_approval' })).toContain('Approve and run')
})

it('含永久刪除時不引導到確認視窗：視窗不能核准，要用指令並輸入確認字串', async () => {
  const text = await nextCard({ status: 'pending_approval', approval_phrase: 'DELETE 3', permanent_files: 3, ops: [{ seq: 1, op: 'remove', permanent: true, status: 'pending', source: 'a' }] })
  expect(text).toContain('並輸入 DELETE 3 確認')
  expect(text).not.toContain('同意執行')
})
