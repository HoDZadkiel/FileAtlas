<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useSession } from '@/composables/useSession'
import { useShellFocus } from '@/composables/useShellFocus'
import Icon, { type IconName } from './Icon.vue'
import TargetPicker from './TargetPicker.vue'
import EmptyState from './EmptyState.vue'

const route = useRoute()
const router = useRouter()
const { state, masked, logout, selectTarget } = useSession()
const navOpen = ref(false)

const NAV: { name: string; label: string; icon: IconName }[] = [
  { name: 'browse', label: '瀏覽', icon: 'folder' },
  { name: 'search', label: '搜尋', icon: 'search' },
  { name: 'dups', label: '重複檔', icon: 'layers' },
  { name: 'changes', label: '變更歷史', icon: 'history' },
  { name: 'stats', label: '統計與掃描', icon: 'chart' },
  { name: 'plans', label: 'Plan', icon: 'plan' },
]

const activeNav = computed(() => (route.meta.nav as string | undefined) ?? 'browse')
const title = computed(() => (route.meta.title as string | undefined) ?? '')
const initial = computed(() => (state.me?.user ?? '?').slice(0, 1))

const sidebar = ref<HTMLElement | null>(null)
const menuBtn = ref<HTMLElement | null>(null)
const mainEl = ref<HTMLElement | null>(null)
const { close: closeNav } = useShellFocus(route, navOpen, { sidebar, menuBtn, main: mainEl })
watch(title, (t) => (document.title = t ? `${t} · FileAtlas` : 'FileAtlas'), { immediate: true })

function onTarget(name: string): void {
  // 換頁完成的同一刻才換 target：先換的話，還沒離開的詳情頁會拿舊編號去查新 target（404）
  const off = router.afterEach(() => {
    off()
    selectTarget(name)
  })
  router.push({ name: 'browse' })
}
</script>

<template>
  <a class="skip-link" href="#main" :inert="navOpen" @click.prevent="mainEl?.focus()">跳到主要內容</a>
  <div class="shell">
    <aside id="sidebar" ref="sidebar" class="sidebar" :class="{ open: navOpen }" aria-label="側邊欄">
      <div class="sidebar-head">
        <RouterLink :to="{ name: 'browse' }" class="brand">
          <img class="brand-mark" src="@/assets/icon-small.svg" alt="" />
          <span class="brand-name">FileAtlas</span>
        </RouterLink>
        <button type="button" class="btn btn-ghost btn-icon sidebar-close" aria-label="關閉選單" @click="closeNav">
          <Icon name="x" />
        </button>
      </div>

      <TargetPicker v-if="state.targets.length" @change="onTarget" />

      <nav v-if="state.target" class="nav" aria-label="主選單">
        <span class="nav-label">功能</span>
        <RouterLink v-for="n in NAV" :key="n.name" :to="{ name: n.name }" :aria-current="activeNav === n.name ? 'page' : undefined">
          <Icon :name="n.icon" />{{ n.label }}
        </RouterLink>
      </nav>

      <div class="sidebar-foot">
        <Icon name="lock" :size="14" />
        <span>網頁只能查看。提出 Plan、核准、還原、purge 都不在網頁上：核准只能在主機的 CLI 執行。</span>
      </div>
    </aside>
    <div v-if="navOpen" class="backdrop" aria-hidden="true" @click="closeNav"></div>

    <div class="main" :inert="navOpen">
      <header class="topbar">
        <button ref="menuBtn" type="button" class="btn btn-ghost btn-icon menu-btn" aria-label="開啟選單" aria-controls="sidebar" :aria-expanded="navOpen" @click="navOpen = true">
          <Icon name="menu" />
        </button>
        <span class="topbar-title">{{ title }}</span>
        <div class="topbar-actions">
          <span v-if="masked" class="badge-masked" title="所有名稱與路徑都是假名"><Icon name="eyeOff" :size="13" /><span class="hide-mobile">masked：名稱皆為假名</span><span class="sr-only">masked 模式</span></span>
          <span class="badge-readonly hide-mobile"><Icon name="shield" :size="13" />唯讀</span>
          <span class="user" :title="`使用者：${state.me?.user}`">
            <span class="avatar" aria-hidden="true">{{ initial }}</span>
            <span class="user-name hide-mobile">{{ state.me?.user }}</span>
            <button type="button" class="btn btn-ghost btn-sm" @click="logout"><Icon name="logout" :size="14" />登出</button>
          </span>
        </div>
      </header>

      <main id="main" ref="mainEl" class="page" tabindex="-1">
        <div v-if="!state.target" class="card">
          <EmptyState icon="database" title="這個帳號沒有可瀏覽的 target" text="請管理員在主機上用 fileatlas user 指令設定可瀏覽的 target。" />
        </div>
        <RouterView v-else v-slot="{ Component, route: r }">
          <component :is="Component" :key="`${state.target}|${r.fullPath}`" />
        </RouterView>
      </main>
    </div>
  </div>
</template>
