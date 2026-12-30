// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, nextTick, type App } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import type { TreeNode } from '@/api/types'
import SizeMap from './SizeMap.vue'

const entry = (id: number, kind: 'dir' | 'file', name: string, size: number): TreeNode => ({ id, kind, name, path: `上層/${name}`, size, modified: null })
let app: App
let root: HTMLElement

async function show(node: TreeNode): Promise<void> {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/browse', name: 'browse', component: { template: '' } }] })
  root = document.createElement('div')
  app = createApp(SizeMap, { node })
  app.use(router).mount(root)
  await nextTick()
}

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(800)
})
afterEach(() => {
  app.unmount()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('點資料夾會往下一層並留在容量圖；檔案沒有連結', async () => {
  await show({ ...entry(1, 'dir', '上層', 100), children: [entry(2, 'dir', '影片', 70), entry(3, 'file', 'a.iso', 30)] })
  const links = [...root.querySelectorAll('a')]
  expect(links).toHaveLength(1)
  const url = new URL(links[0]?.getAttribute('href') as string, 'http://x')
  expect(url.searchParams.get('path')).toBe('上層/影片')
  expect(url.searchParams.get('view')).toBe('map')
})

it('沒有列出的項目也占面積，否則其他項目的占比看起來會偏大', async () => {
  await show({ ...entry(1, 'dir', '上層', 100), children: [entry(2, 'dir', '影片', 40)], more: { count: 9, size: 60 } })
  const rest = root.querySelector('.tile.rest') as HTMLElement
  expect(rest.textContent).toContain('60%')
  expect(root.querySelector('.tile.dir')?.textContent).toContain('40%')
})

it('太小放不下文字的方塊，指向時仍看得到名稱', async () => {
  await show({ ...entry(1, 'dir', '上層', 10000), children: [entry(2, 'file', 'big.iso', 9990), entry(3, 'file', 'tiny.txt', 10)] })
  const tiny = [...root.querySelectorAll('.tile')].find((x) => x.getAttribute('aria-label')?.includes('tiny.txt')) as HTMLElement
  expect(tiny.textContent).toBe('')
  tiny.dispatchEvent(new MouseEvent('mouseenter'))
  await nextTick()
  expect(root.querySelector('.size-map-info')?.textContent).toContain('tiny.txt')
  expect(root.querySelector('.size-map-info')?.textContent).toContain('<1%')
})

it('檔案依類型上色，圖例與說明用文字寫出類型，只列這一層有的', async () => {
  const file = (id: number, name: string, ext: string | null): TreeNode => ({ ...entry(id, 'file', name, 50), ext })
  await show({ ...entry(1, 'dir', '上層', 150), children: [file(2, 'a.jpg', 'jpg'), file(3, 'b.mp4', 'mp4'), file(4, 'c', null)] })
  expect([...root.querySelectorAll('.tile')].map((x) => x.className)).toEqual(['tile file type-image', 'tile file type-media', 'tile file type-other'])
  expect([...root.querySelectorAll('.size-map-legend span')].map((x) => x.textContent)).toEqual(['圖片', '影片與音訊', '其他檔案'])
  expect(root.querySelector('.type-image.tile')?.getAttribute('aria-label')).toContain('圖片')
})

it('都是空的項目時說明原因，不留一塊空白', async () => {
  await show({ ...entry(1, 'dir', '上層', 0), children: [entry(2, 'file', 'empty.txt', 0)] })
  expect(root.querySelector('.tile')).toBeNull()
  expect(root.textContent).toContain('沒有占用容量')
})
