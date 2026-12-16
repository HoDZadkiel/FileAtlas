// 框架的鍵盤焦點（AppShell 與設定 App 共用，WCAG 2.2 AA）：手機選單開啟時焦點鎖在選單內、Esc 關閉並還給開啟按鈕；
// 換頁後焦點移到新頁面的 h1。
import { nextTick, onBeforeUnmount, onMounted, watch, type Ref } from 'vue'
import type { RouteLocationNormalizedLoaded } from 'vue-router'

const DESKTOP = '(min-width: 861px)' // 與 app.css 的斷點相同
const WAIT_MS = 10000

export function useShellFocus(
  route: RouteLocationNormalizedLoaded,
  open: Ref<boolean>,
  els: { sidebar: Ref<HTMLElement | null>; menuBtn: Ref<HTMLElement | null>; main: Ref<HTMLElement | null> },
): { close: () => void } {
  let observer: MutationObserver | null = null
  let timer = 0

  function stopWaiting(): void {
    observer?.disconnect()
    observer = null
    window.clearTimeout(timer)
  }

  /** 頁面元件與資料都是之後才出現：等目標元素出現再移焦點；使用者先移走焦點就不搶。 */
  function focusWhenReady(find: () => HTMLElement | null): void {
    stopWaiting()
    const attempt = (): boolean => {
      const active = document.activeElement
      if (active && active !== document.body && active.isConnected && !els.sidebar.value?.contains(active)) return true
      const el = find()
      if (!el) return false
      if (el.tabIndex < 0) el.tabIndex = -1
      el.focus({ preventScroll: true })
      return true
    }
    if (attempt() || !els.main.value) return
    observer = new MutationObserver(() => attempt() && stopWaiting())
    observer.observe(els.main.value, { childList: true, subtree: true })
    timer = window.setTimeout(stopWaiting, WAIT_MS)
  }

  function close(): void {
    if (!open.value) return
    open.value = false
    nextTick(() => els.menuBtn.value?.focus())
  }

  function onKey(ev: KeyboardEvent): void {
    if (!open.value) return
    if (ev.key === 'Escape') {
      ev.preventDefault()
      close()
    } else if (ev.key === 'Tab') {
      const all = [...(els.sidebar.value?.querySelectorAll<HTMLElement>('a[href], button, select') ?? [])].filter((e) => !e.matches(':disabled'))
      const edge = ev.shiftKey ? all[0] : all[all.length - 1]
      if (document.activeElement === edge || !els.sidebar.value?.contains(document.activeElement)) {
        ev.preventDefault()
        ;(ev.shiftKey ? all[all.length - 1] : all[0])?.focus()
      }
    }
  }

  // 開著選單時把視窗拉寬：側邊欄變回固定版型，不能還鎖著主要內容
  const onWide = (ev: MediaQueryListEvent): void => {
    if (ev.matches) open.value = false
  }
  const wide = window.matchMedia(DESKTOP)

  watch(open, (v) => {
    if (v) nextTick(() => els.sidebar.value?.querySelector<HTMLElement>('.nav a')?.focus())
  })
  watch(
    () => [route.name, route.fullPath] as const,
    ([name], [oldName]) => {
      open.value = false
      if (!oldName) return // 第一次載入：不搶焦點
      // 同一頁只換篩選條件時，焦點留在原本操作的控制項（頁面重新產生，用 id 找回）
      const id = name === oldName ? document.activeElement?.id : ''
      const page = els.main.value?.firstElementChild
      nextTick(() =>
        focusWhenReady(() => {
          if (els.main.value?.firstElementChild === page && page?.isConnected && name !== oldName) return null // 還是舊頁面
          const same = id ? document.getElementById(id) : null
          if (id && !same && els.main.value?.querySelector('[aria-busy=true]')) return null // 資料載入後控制項才會出現
          return same ?? els.main.value?.querySelector<HTMLElement>('h1') ?? null
        }),
      )
    },
  )
  onMounted(() => {
    document.addEventListener('keydown', onKey)
    wide.addEventListener('change', onWide)
  })
  onBeforeUnmount(() => {
    stopWaiting()
    document.removeEventListener('keydown', onKey)
    wide.removeEventListener('change', onWide)
  })
  return { close }
}
