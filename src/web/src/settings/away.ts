// 設定視窗關到系統匣時 WebView2 不會觸發 visibilitychange，document.hidden 也還是 false，所以由 launcher.py 通知頁面。
import { ref } from 'vue'

export const away = ref(false)
window.addEventListener('fileatlas:hidden', () => (away.value = true))
window.addEventListener('fileatlas:shown', () => (away.value = false))
