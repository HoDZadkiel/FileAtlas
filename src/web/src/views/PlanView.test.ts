// @vitest-environment jsdom
// 使用者可能只在網頁看完整的操作清單，再到 CLI 核准：偽裝過的名稱在這裡就要看得出來。
import { expect, it, vi } from 'vitest'
import { createApp } from 'vue'

const { get } = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/api/client', async (real) => ({ ...(await real<object>()), api: { get } }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: { id: '1' } }) }))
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
