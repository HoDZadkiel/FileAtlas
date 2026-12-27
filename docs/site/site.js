// 主題切換（記住選擇）、複製按鈕、安裝方式分頁
const root = document.documentElement
const themeBtn = document.getElementById('theme')
function paint() {
  themeBtn.setAttribute('aria-label', root.dataset.theme === 'dark' ? '切換成淺色' : '切換成深色')
}
themeBtn.addEventListener('click', () => {
  root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark'
  try { localStorage.setItem('fileatlas-site-theme', root.dataset.theme) } catch { /* 無法儲存時只影響這次瀏覽 */ }
  paint()
})
paint()

for (const btn of document.querySelectorAll('.copy')) {
  btn.addEventListener('click', async () => {
    const label = btn.querySelector('span')
    const pre = btn.closest('.cf-code').querySelector('pre')
    try {
      await navigator.clipboard.writeText(pre.textContent.trim())
      label.textContent = '已複製'
    } catch {
      getSelection().selectAllChildren(pre)
      label.textContent = '已選取，請按 Ctrl+C'
    }
    setTimeout(() => { label.textContent = '複製' }, 2000)
  })
}

const tabs = [...document.querySelectorAll('[role=tab]')]
function pick(tab) {
  for (const t of tabs) {
    const on = t === tab
    t.setAttribute('aria-selected', on)
    t.tabIndex = on ? 0 : -1
    document.getElementById(t.getAttribute('aria-controls')).hidden = !on
  }
}
tabs.forEach((t, i) => {
  t.addEventListener('click', () => pick(t))
  t.addEventListener('keydown', (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key]
    if (!step) return
    e.preventDefault()
    const next = tabs[(i + step + tabs.length) % tabs.length]
    pick(next)
    next.focus()
  })
})
