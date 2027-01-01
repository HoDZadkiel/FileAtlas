<script setup lang="ts">
// 設定 App 的框架：側邊欄（資料夾、服務、API key、agent 紀錄、使用教學、設定、關於）＋頂列。只在本機執行，核准 Plan 仍只在 CLI。
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { t } from '@/i18n'
import Icon, { type IconName } from '@/components/Icon.vue'
import { useShellFocus } from '@/composables/useShellFocus'
import WindowControls from './components/WindowControls.vue'

const route = useRoute()
const navOpen = ref(false)
const NAV: { name: string; label: string; icon: IconName }[] = [
  { name: 'folders', label: 'app.nav.folders', icon: 'folder' },
  { name: 'service', label: 'app.nav.service', icon: 'database' },
  { name: 'keys', label: 'app.nav.keys', icon: 'lock' },
  { name: 'audit', label: 'app.nav.audit', icon: 'history' },
  { name: 'guide', label: 'app.nav.guide', icon: 'book' },
  { name: 'settings', label: 'app.nav.settings', icon: 'sliders' },
  { name: 'about', label: 'app.nav.about', icon: 'info' },
]
const title = computed(() => (route.meta.title ? t(route.meta.title as string) : ''))
const sidebar = ref<HTMLElement | null>(null)
const menuBtn = ref<HTMLElement | null>(null)
const mainEl = ref<HTMLElement | null>(null)
const { close: closeNav } = useShellFocus(route, navOpen, { sidebar, menuBtn, main: mainEl })
watch(() => (title.value ? `${title.value} · ` : '') + t('app.title'), (s) => (document.title = s), { immediate: true })
</script>

<template>
  <a class="skip-link" href="#main" :inert="navOpen" @click.prevent="mainEl?.focus()">{{ t('common.shell.skip') }}</a>
  <div class="shell">
    <aside id="sidebar" ref="sidebar" class="sidebar" :class="{ open: navOpen }" :aria-label="t('common.shell.sidebar')">
      <div class="sidebar-head">
        <RouterLink :to="{ name: 'folders' }" class="brand">
          <img class="brand-mark" src="@/assets/icon-small.svg" alt="" />
          <span class="brand-name">{{ t('app.title') }}</span>
        </RouterLink>
        <button type="button" class="btn btn-ghost btn-icon sidebar-close" :aria-label="t('common.shell.closeMenu')" @click="closeNav">
          <Icon name="x" />
        </button>
      </div>
      <nav class="nav" :aria-label="t('common.shell.mainMenu')">
        <span class="nav-label">{{ t('app.nav.heading') }}</span>
        <RouterLink v-for="n in NAV" :key="n.name" :to="{ name: n.name }" :aria-current="route.name === n.name ? 'page' : undefined">
          <Icon :name="n.icon" />{{ t(n.label) }}
        </RouterLink>
      </nav>
      <div class="sidebar-foot">
        <Icon name="shield" :size="14" />
        <span>{{ t('app.foot') }}</span>
      </div>
    </aside>
    <div v-if="navOpen" class="backdrop" aria-hidden="true" @click="closeNav"></div>
    <div class="main" :inert="navOpen">
      <header class="topbar">
        <button ref="menuBtn" type="button" class="btn btn-ghost btn-icon menu-btn" :aria-label="t('common.shell.openMenu')" aria-controls="sidebar" :aria-expanded="navOpen" @click="navOpen = true">
          <Icon name="menu" />
        </button>
        <span class="topbar-title">{{ title }}</span>
        <div class="topbar-actions">
          <span class="badge-readonly hide-mobile"><Icon name="shield" :size="13" />{{ t('app.badge') }}</span>
        </div>
      </header>
      <main id="main" ref="mainEl" class="page" tabindex="-1">
        <RouterView />
      </main>
    </div>
  </div>
  <WindowControls />
</template>
