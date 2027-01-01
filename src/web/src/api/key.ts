// 登入 session 的另一半。cookie 不分埠，本機其他埠上的程式也收得到，所以後端另外要求只有這個頁面有的 key。
// 只在登入時（密碼登入的回應，或設定 App 的連結開啟的頁面）給一次；存在 localStorage（分埠），重新整理與其他分頁都能用。
const KEY = 'fa.key'
const SEEN = 'fa.seen'

export function readKey(): string | null {
  try {
    return localStorage.getItem(KEY)
  } catch {
    return null // 瀏覽器不允許儲存資料：同時也沒有 cookie，等於沒有登入
  }
}

export function saveKey(key: string | null): void {
  try {
    if (key) localStorage.setItem(KEY, key)
    else localStorage.removeItem(KEY)
  } catch {
    /* 同上 */
  }
}

/** 最後一次查詢成功的時間；所有分頁共用，和伺服器計算閒置的方式一致。 */
export function lastSeen(): number {
  try {
    return Number(localStorage.getItem(SEEN))
  } catch {
    return 0
  }
}

export function markSeen(): void {
  try {
    localStorage.setItem(SEEN, String(Date.now()))
  } catch {
    /* 同上 */
  }
}

/** 從設定 App 的連結開啟（/ui/open）：取出頁面帶來的 key，並把網址換回 /ui/。要在 router 讀取網址之前執行。 */
export function takeOpenedKey(): void {
  const meta = document.querySelector<HTMLMetaElement>('meta[name="fileatlas-key"]')
  if (!meta) return
  saveKey(meta.content)
  meta.remove()
  history.replaceState(null, '', './')
}
