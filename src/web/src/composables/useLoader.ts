// 頁面資料載入：loading / error / data，依來源（路由參數、目前 target）變動自動重抓，並丟棄過期回應。
import { ref, shallowRef, watch, type Ref, type WatchSource } from 'vue'
import { HttpError } from '@/api/client'

export function useLoader<T>(source: WatchSource<unknown>, fetcher: () => Promise<T>) {
  const data = shallowRef<T | null>(null) as Ref<T | null>
  const error = ref<string | null>(null)
  const missing = ref(false) // 404／422：網址指的東西不存在，重試也沒用
  const loading = ref(true)
  let seq = 0

  async function run(): Promise<void> {
    const mine = ++seq
    loading.value = true
    error.value = null
    missing.value = false
    try {
      const result = await fetcher()
      if (mine === seq) data.value = result
    } catch (err) {
      if (mine !== seq) return
      if (err instanceof HttpError && err.status === 401) return // 已回登入頁
      missing.value = err instanceof HttpError && (err.status === 404 || err.status === 422)
      error.value = err instanceof Error ? err.message : String(err)
      data.value = null
    } finally {
      if (mine === seq) loading.value = false
    }
  }

  watch(source, run, { immediate: true, deep: true })
  return { data, error, missing, loading, reload: run }
}

/** cursor 式「載入更多」：first() 重新開始，more() 接續。 */
export function useCursorList<T>(fetchPage: (cursor: string | null) => Promise<{ items: T[]; next_cursor: string | null }>) {
  const items = ref<T[]>([]) as Ref<T[]>
  const cursor = ref<string | null>(null)
  const loadingMore = ref(false)
  const moreError = ref<string | null>(null)

  function reset(first: { items: T[]; next_cursor: string | null }): void {
    items.value = [...first.items]
    cursor.value = first.next_cursor
    moreError.value = null
  }

  async function more(): Promise<void> {
    if (!cursor.value || loadingMore.value) return
    loadingMore.value = true
    moreError.value = null
    try {
      const next = await fetchPage(cursor.value)
      items.value = [...items.value, ...next.items]
      cursor.value = next.next_cursor
    } catch (err) {
      moreError.value = err instanceof Error ? err.message : String(err)
    } finally {
      loadingMore.value = false
    }
  }

  return { items, cursor, loadingMore, moreError, reset, more }
}
