// 主題切換（記住選擇）、語言選單、複製按鈕、安裝方式分頁
const root = document.documentElement
const text = {
  en: { light: 'Switch to light theme', dark: 'Switch to dark theme', copy: 'Copy', copied: 'Copied', manual: 'Selected. Press Ctrl+C' },
  'zh-Hant': { light: '切換成淺色', dark: '切換成深色', copy: '複製', copied: '已複製', manual: '已選取，請按 Ctrl+C' },
  'zh-Hans': { light: '切换成浅色', dark: '切换成深色', copy: '复制', copied: '已复制', manual: '已选中，请按 Ctrl+C' },
  ja: { light: 'ライトテーマに切り替え', dark: 'ダークテーマに切り替え', copy: 'コピー', copied: 'コピーしました', manual: '選択しました。Ctrl+C を押してください' },
}[root.lang]
const themeBtn = document.getElementById('theme')
function paint() {
  themeBtn.setAttribute('aria-label', root.dataset.theme === 'dark' ? text.light : text.dark)
}
themeBtn.addEventListener('click', () => {
  root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark'
  try { localStorage.setItem('fileatlas-site-theme', root.dataset.theme) } catch { /* 無法儲存時只影響這次瀏覽 */ }
  paint()
})
paint()

// 點選單以外的地方或按 Esc 時收起語言選單
const menu = document.querySelector('.lang')
document.addEventListener('click', (e) => { if (!menu.contains(e.target)) menu.open = false })
menu.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape' || !menu.open) return
  menu.open = false
  menu.querySelector('summary').focus()
})

for (const btn of document.querySelectorAll('.copy')) {
  btn.addEventListener('click', async () => {
    const label = btn.querySelector('span')
    const pre = btn.closest('.cf-code').querySelector('pre')
    try {
      await navigator.clipboard.writeText(pre.textContent.trim())
      label.textContent = text.copied
    } catch {
      getSelection().selectAllChildren(pre)
      label.textContent = text.manual
    }
    setTimeout(() => { label.textContent = text.copy }, 2000)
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
