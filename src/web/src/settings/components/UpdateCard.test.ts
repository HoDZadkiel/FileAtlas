// @vitest-environment jsdom
// 升級會關閉 FileAtlas 並執行下載的程式：開頁面不能自動連線，安裝前一定先確認使用者看到的版本。
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, type App } from 'vue'

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('../api', () => ({ api: { get, post } }))
import UpdateCard from './UpdateCard.vue'

const idle = { current: '0.1.0', phase: 'idle', latest: null, newer: false, size: 0, done: 0, error: null, installed: true, available: false }
const found = { ...idle, phase: 'checked', latest: '0.2.0', newer: true, size: 2_000_000, available: true }
let app: App
let el: HTMLElement
const flush = () => new Promise((r) => setTimeout(r, 0))
const button = (text: string) => [...el.querySelectorAll('button')].find((b) => b.textContent === text)
const checkFinds = async (state: object) => {
  post.mockResolvedValueOnce(state)
  button('檢查更新')!.click()
  await flush()
}

beforeEach(async () => {
  get.mockReset().mockResolvedValue(idle)
  post.mockReset()
  el = document.createElement('div')
  app = createApp(UpdateCard)
  app.mount(el)
  await flush()
})
afterEach(() => app.unmount())

it('開啟頁面只讀目前狀態，不會自己檢查更新', () => {
  expect(get).toHaveBeenCalledWith('/update')
  expect(post).not.toHaveBeenCalled()
})

it('先說明後果再安裝，送出的是畫面上的版本', async () => {
  await checkFinds(found)
  button('下載並升級')!.click()
  await flush()
  expect(post).toHaveBeenCalledTimes(1) // 只有檢查，還沒安裝
  expect(el.textContent).toContain('要升級到 0.2.0 嗎？')
  post.mockResolvedValueOnce({ ...found, phase: 'downloading', done: 500_000 })
  button('開始升級')!.click()
  await flush()
  expect(post).toHaveBeenLastCalledWith('/update/install', undefined, { version: '0.2.0', confirm: true })
  expect(el.querySelector('progress')!.value).toBe(500_000)
  expect(button('檢查更新')).toBeUndefined() // 下載中不能再按
})

it('只有會升級的按鈕用黃色，和檢查、取消區分', async () => {
  const yellow = () => [...el.querySelectorAll('.btn-upgrade')].map((b) => b.textContent)
  expect(yellow()).toEqual([])
  await checkFinds(found)
  expect(yellow()).toEqual(['下載並升級'])
  button('下載並升級')!.click()
  await flush()
  expect(yellow()).toEqual(['開始升級'])
})

it('先不要：不會安裝', async () => {
  await checkFinds(found)
  button('下載並升級')!.click()
  await flush()
  button('先不要')!.click()
  await flush()
  expect(post).toHaveBeenCalledTimes(1)
  expect(button('下載並升級')).toBeTruthy()
})

it('不是安裝版時只給下載頁，不提供直接升級', async () => {
  await checkFinds({ ...found, installed: false })
  expect(button('下載並升級')).toBeUndefined()
  expect(button('開啟下載頁')).toBeTruthy()
})

it('檢查失敗時顯示原因，不會說已經是最新版本', async () => {
  post.mockRejectedValueOnce(new Error('無法檢查更新'))
  button('檢查更新')!.click()
  await flush()
  expect(el.querySelector('[role="alert"]')!.textContent).toContain('無法檢查更新')
  expect(el.textContent).not.toContain('已經是最新版本')
})
