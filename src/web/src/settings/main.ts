// 本機設定 App（M15b，D43）的入口：與唯讀網頁（/ui）共用樣式與元件，但是獨立的頁面與 API。
import { createApp } from 'vue'
import { createRouter, createWebHashHistory } from 'vue-router'
import SettingsApp from './SettingsApp.vue'
import '../styles/app.css'

const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', redirect: '/folders' },
    { path: '/folders', name: 'folders', component: () => import('./views/FoldersView.vue'), meta: { title: '資料夾' } },
    { path: '/service', name: 'service', component: () => import('./views/ServiceView.vue'), meta: { title: '服務' } },
    { path: '/keys', name: 'keys', component: () => import('./views/KeysView.vue'), meta: { title: 'API key' } },
    { path: '/audit', name: 'audit', component: () => import('./views/AuditView.vue'), meta: { title: 'agent 紀錄' } },
    { path: '/guide', name: 'guide', component: () => import('./views/GuideView.vue'), meta: { title: '使用教學' } },
    { path: '/settings', name: 'settings', component: () => import('./views/SettingsView.vue'), meta: { title: '設定' } },
    { path: '/:pathMatch(.*)*', redirect: '/folders' },
  ],
  scrollBehavior: () => ({ top: 0 }),
})

createApp(SettingsApp).use(router).mount('#app')
