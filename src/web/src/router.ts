// hash 模式，網址沿用 M8（#/browse?path=、#/file?id=、#/search?...、#/dups、#/changes?days=、#/stats、
// #/plans?status=、#/plan?id=），舊書籤仍可用；伺服器只需提供 /ui/ 一個頁面。
import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'

export interface NavMeta {
  title: string
  nav: string
}

const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/browse' },
  { path: '/browse', name: 'browse', component: () => import('@/views/BrowseView.vue'), meta: { title: '瀏覽', nav: 'browse' } },
  { path: '/file', name: 'file', component: () => import('@/views/FileView.vue'), meta: { title: '檔案詳情', nav: 'browse' } },
  { path: '/search', name: 'search', component: () => import('@/views/SearchView.vue'), meta: { title: '搜尋', nav: 'search' } },
  { path: '/dups', name: 'dups', component: () => import('@/views/DupsView.vue'), meta: { title: '重複檔', nav: 'dups' } },
  { path: '/changes', name: 'changes', component: () => import('@/views/ChangesView.vue'), meta: { title: '變更歷史', nav: 'changes' } },
  { path: '/stats', name: 'stats', component: () => import('@/views/StatsView.vue'), meta: { title: '統計與掃描', nav: 'stats' } },
  { path: '/plans', name: 'plans', component: () => import('@/views/PlansView.vue'), meta: { title: 'Plan', nav: 'plans' } },
  { path: '/plan', name: 'plan', component: () => import('@/views/PlanView.vue'), meta: { title: 'Plan 內容', nav: 'plans' } },
  { path: '/:pathMatch(.*)*', redirect: '/browse' },
]

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})
