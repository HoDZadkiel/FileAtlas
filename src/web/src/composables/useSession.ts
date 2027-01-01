// 登入狀態、可看的 target 與目前 target（不用 Pinia，D31）。
import { computed, reactive, readonly } from 'vue'
import { t } from '@/i18n'
import { api, HttpError, onUnauthorized } from '@/api/client'
import { lastSeen, readKey, saveKey } from '@/api/key'
import type { Me, TargetItem } from '@/api/types'

type Phase = 'booting' | 'login' | 'ready'

const state = reactive({
  phase: 'booting' as Phase,
  me: null as Me | null,
  targets: [] as TargetItem[],
  target: null as string | null,
  loginMessage: null as string | null,
})

const STORE_KEY = 'fa.target'

function storeGet(): string | null {
  try {
    return sessionStorage.getItem(STORE_KEY)
  } catch {
    return null
  }
}

function storeSet(v: string): void {
  try {
    sessionStorage.setItem(STORE_KEY, v)
  } catch {
    /* 私密模式等情況：忽略 */
  }
}

function toLogin(message: string | null): void {
  state.phase = 'login'
  state.me = null
  state.targets = []
  state.loginMessage = message
}

onUnauthorized((message) => toLogin(message))

let loadedKey: string | null = null // 畫面上的資料屬於哪一次登入

async function load(): Promise<void> {
  loadedKey = readKey()
  try {
    state.me = await api.get<Me>('/me')
  } catch (err) {
    if (err instanceof HttpError && err.status === 401) return // 已切到登入畫面
    throw err
  }
  const res = await api.get<{ items: TargetItem[] }>('/targets')
  state.targets = res.items
  const wanted = storeGet()
  state.target = (res.items.find((t) => t.name === wanted) ?? res.items[0])?.name ?? null
  state.loginMessage = null
  state.phase = 'ready'
}

async function login(username: string, password: string): Promise<void> {
  await api.login(username, password)
  await load()
}

async function logout(): Promise<void> {
  try {
    await api.logout()
  } catch (err) {
    // 只有 401（登入早已失效）等於已登出；其他失敗時 cookie 仍然有效，不能顯示已登出
    if (!(err instanceof HttpError && err.status === 401)) throw err
  }
  toLogin(t('ui.loggedOut'))
}

/** 其他分頁登出、換帳號，或閒置到時間：這個分頁也要清掉畫面上的檔名，不能等到下一次查詢才發現。 */
function sync(): void {
  const key = readKey()
  if (key !== loadedKey) {
    loadedKey = key
    if (state.phase === 'ready') toLogin(key ? null : t('ui.loggedOut'))
    if (key) load().catch(() => {}) // 失敗時留在登入頁
  } else if (state.phase === 'ready' && state.me && Date.now() - lastSeen() >= state.me.idle_minutes * 60_000) {
    saveKey(null)
    toLogin(t('ui.sessionExpired'))
  }
}

window.addEventListener('storage', sync)
window.addEventListener('pageshow', sync) // 按上一頁回來時，頁面是原樣恢復的
document.addEventListener('visibilitychange', sync)
setInterval(sync, 30_000)

function selectTarget(name: string): void {
  state.target = name
  storeSet(name)
}

const current = computed(() => state.targets.find((t) => t.name === state.target) ?? null)
const masked = computed(() => current.value?.display === 'masked')

export function useSession() {
  return { state: readonly(state), current, masked, load, login, logout, selectTarget }
}
