// 本機設定 App（M15b，D43）的入口：與唯讀網頁（/ui）共用樣式與元件，但是獨立的頁面與 API。
import { createApp } from 'vue'
import { createRouter, createWebHashHistory } from 'vue-router'
import { matchLanguage, startI18n } from '../i18n'
import { api, takeClaim } from './api'
import ApprovalView from './views/ApprovalView.vue'
import SettingsApp from './SettingsApp.vue'
import '../styles/app.css'

takeClaim()
const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', redirect: '/folders' },
    { path: '/folders', name: 'folders', component: () => import('./views/FoldersView.vue'), meta: { title: 'app.nav.folders' } },
    { path: '/service', name: 'service', component: () => import('./views/ServiceView.vue'), meta: { title: 'app.nav.service' } },
    { path: '/keys', name: 'keys', component: () => import('./views/KeysView.vue'), meta: { title: 'app.nav.keys' } },
    { path: '/audit', name: 'audit', component: () => import('./views/AuditView.vue'), meta: { title: 'app.nav.audit' } },
    { path: '/guide', name: 'guide', component: () => import('./views/GuideView.vue'), meta: { title: 'app.nav.guide' } },
    { path: '/settings', name: 'settings', component: () => import('./views/SettingsView.vue'), meta: { title: 'app.nav.settings' } },
    { path: '/about', name: 'about', component: () => import('./views/AboutView.vue'), meta: { title: 'app.nav.about' } },
    { path: '/:pathMatch(.*)*', redirect: '/folders' },
  ],
  scrollBehavior: () => ({ top: 0 }),
})

await startI18n(['common', 'app'], async () => {
  try {
    return (await api.get<{ language: string }>('/language')).language
  } catch {
    return matchLanguage(navigator.languages) // 例如連結已失效：頁面仍要開得起來，才看得到原因
  }
})
// 計畫確認視窗（D54）只有這一個畫面，沒有選單，也不能換到設定
if (location.hash === '#/approve') createApp(ApprovalView).mount('#app')
else createApp(SettingsApp).use(router).mount('#app')
