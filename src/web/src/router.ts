// hash 模式，網址沿用 M8（#/browse?path=、#/file?id=、#/search?...、#/dups、#/changes?days=、#/stats、
// #/plans?status=、#/plan?id=），舊書籤仍可用；伺服器只需提供 /ui/ 一個頁面。
import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'

export interface NavMeta {
  title: string // 語言檔的 key
  nav: string
}

const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/browse' },
  { path: '/browse', name: 'browse', component: () => import('@/views/BrowseView.vue'), meta: { title: 'ui.nav.browse', nav: 'browse' } },
  { path: '/file', name: 'file', component: () => import('@/views/FileView.vue'), meta: { title: 'ui.pageTitle.file', nav: 'browse' } },
  { path: '/search', name: 'search', component: () => import('@/views/SearchView.vue'), meta: { title: 'ui.nav.search', nav: 'search' } },
  { path: '/dups', name: 'dups', component: () => import('@/views/DupsView.vue'), meta: { title: 'ui.nav.dups', nav: 'dups' } },
  { path: '/changes', name: 'changes', component: () => import('@/views/ChangesView.vue'), meta: { title: 'ui.nav.changes', nav: 'changes' } },
  { path: '/stats', name: 'stats', component: () => import('@/views/StatsView.vue'), meta: { title: 'ui.nav.stats', nav: 'stats' } },
  { path: '/plans', name: 'plans', component: () => import('@/views/PlansView.vue'), meta: { title: 'ui.nav.plans', nav: 'plans' } },
  { path: '/plan', name: 'plan', component: () => import('@/views/PlanView.vue'), meta: { title: 'ui.pageTitle.plan', nav: 'plans' } },
  { path: '/:pathMatch(.*)*', redirect: '/browse' },
]

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})
