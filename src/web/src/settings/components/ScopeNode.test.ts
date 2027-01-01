// @vitest-environment jsdom
// 勾選的資料夾決定 agent 看得到什麼：名稱很像的兩個資料夾要分得出來，送出的仍是實際的路徑。
import { expect, it, vi } from 'vitest'
import { createApp } from 'vue'

const { get } = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('../api', () => ({ api: { get } }))
import ScopeNode from './ScopeNode.vue'

it('看不見的字元與空白顯示成代碼，勾選時送出原本的路徑', async () => {
  const dir = (name: string) => ({ path: name, name, files: 1, size: 1, has_dirs: true })
  get.mockResolvedValue({ items: [dir('合約'), dir('合約\u200b'), dir('合約 ')] })
  const toggled: string[] = []
  const el = document.createElement('div')
  const app = createApp(ScopeNode, { target: 't', path: '', selected: [], covered: false, onToggle: (p: string) => toggled.push(p) })
  app.mount(el)
  await vi.waitFor(() => expect(el.querySelectorAll('.scope-row')).toHaveLength(3))
  expect([...el.querySelectorAll('.scope-label')].map((x) => x.textContent)).toEqual(['合約', '合約<U+200B>', '合約<U+0020>'])
  expect(new Set([...el.querySelectorAll('button')].map((x) => x.getAttribute('aria-label'))).size).toBe(3)
  el.querySelectorAll('input')[1]!.dispatchEvent(new Event('change'))
  expect(toggled).toEqual(['合約\u200b'])
  app.unmount()
})
