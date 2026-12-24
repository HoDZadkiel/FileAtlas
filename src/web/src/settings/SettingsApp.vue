<script setup lang="ts">
// 設定 App 的框架：側邊欄（資料夾、服務、API key、agent 紀錄、使用教學、設定）＋頂列。只在本機執行，核准 Plan 仍只在 CLI。
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import Icon, { type IconName } from '@/components/Icon.vue'
import { useShellFocus } from '@/composables/useShellFocus'

const route = useRoute()
const navOpen = ref(false)
const NAV: { name: string; label: string; icon: IconName }[] = [
  { name: 'folders', label: '資料夾', icon: 'folder' },
  { name: 'service', label: '服務', icon: 'database' },
  { name: 'keys', label: 'API key', icon: 'lock' },
  { name: 'audit', label: 'agent 紀錄', icon: 'history' },
  { name: 'guide', label: '使用教學', icon: 'book' },
  { name: 'settings', label: '設定', icon: 'sliders' },
]
const title = computed(() => (route.meta.title as string | undefined) ?? '')
const sidebar = ref<HTMLElement | null>(null)
const menuBtn = ref<HTMLElement | null>(null)
const mainEl = ref<HTMLElement | null>(null)
const { close: closeNav } = useShellFocus(route, navOpen, { sidebar, menuBtn, main: mainEl })
watch(title, (t) => (document.title = t ? `${t} · FileAtlas 設定` : 'FileAtlas 設定'), { immediate: true })
</script>

<template>
  <a class="skip-link" href="#main" :inert="navOpen" @click.prevent="mainEl?.focus()">跳到主要內容</a>
  <div class="shell">
    <aside id="sidebar" ref="sidebar" class="sidebar" :class="{ open: navOpen }" aria-label="側邊欄">
      <div class="sidebar-head">
        <RouterLink :to="{ name: 'folders' }" class="brand">
          <img class="brand-mark" src="@/assets/icon-small.svg" alt="" />
          <span class="brand-name">FileAtlas 設定</span>
        </RouterLink>
        <button type="button" class="btn btn-ghost btn-icon sidebar-close" aria-label="關閉選單" @click="closeNav">
          <Icon name="x" />
        </button>
      </div>
      <nav class="nav" aria-label="主選單">
        <span class="nav-label">管理</span>
        <RouterLink v-for="n in NAV" :key="n.name" :to="{ name: n.name }" :aria-current="route.name === n.name ? 'page' : undefined">
          <Icon :name="n.icon" />{{ n.label }}
        </RouterLink>
      </nav>
      <div class="sidebar-foot">
        <Icon name="shield" :size="14" />
        <span>只在這台電腦上使用。核准 Plan、purge 仍只能在 CLI 執行；永久移除只能在設定檔開啟。</span>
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
          <span class="badge-readonly hide-mobile"><Icon name="shield" :size="13" />本機設定</span>
        </div>
      </header>
      <main id="main" ref="mainEl" class="page" tabindex="-1">
        <RouterView />
      </main>
    </div>
  </div>
</template>
