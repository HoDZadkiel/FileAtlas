<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { t } from '@/i18n'
import { useSession } from '@/composables/useSession'
import { saveLanguage } from '@/language'
import { useShellFocus } from '@/composables/useShellFocus'
import Icon, { type IconName } from './Icon.vue'
import LanguageSelect from './LanguageSelect.vue'
import TargetPicker from './TargetPicker.vue'
import EmptyState from './EmptyState.vue'
import IndexNotice from './IndexNotice.vue'

const route = useRoute()
const router = useRouter()
const { state, masked, logout, selectTarget, leavePage } = useSession()
const navOpen = ref(false)
const logoutError = ref<string | null>(null)

const NAV: { name: string; label: string; icon: IconName }[] = [
  { name: 'browse', label: 'ui.nav.browse', icon: 'folder' },
  { name: 'search', label: 'ui.nav.search', icon: 'search' },
  { name: 'dups', label: 'ui.nav.dups', icon: 'layers' },
  { name: 'changes', label: 'ui.nav.changes', icon: 'history' },
  { name: 'stats', label: 'ui.nav.stats', icon: 'chart' },
  { name: 'plans', label: 'ui.nav.plans', icon: 'plan' },
]

const activeNav = computed(() => (route.meta.nav as string | undefined) ?? 'browse')
const title = computed(() => (route.meta.title ? t(route.meta.title as string) : ''))
const initial = computed(() => (state.me?.user ?? '?').slice(0, 1))

const sidebar = ref<HTMLElement | null>(null)
const menuBtn = ref<HTMLElement | null>(null)
const mainEl = ref<HTMLElement | null>(null)
const { close: closeNav } = useShellFocus(route, navOpen, { sidebar, menuBtn, main: mainEl })
watch(() => route.fullPath, leavePage, { flush: 'sync' }) // 要在新頁面送出查詢之前
watch(title, (t) => (document.title = t ? `${t} · FileAtlas` : 'FileAtlas'), { immediate: true })

async function onLogout(): Promise<void> {
  logoutError.value = null
  try {
    await logout()
  } catch (err) {
    logoutError.value = err instanceof Error ? err.message : String(err)
    window.scrollTo({ top: 0 }) // 訊息在頁面最上方，捲到下面時要看得到
  }
}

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
  <a class="skip-link" href="#main" :inert="navOpen" @click.prevent="mainEl?.focus()">{{ t('common.shell.skip') }}</a>
  <div class="shell">
    <aside id="sidebar" ref="sidebar" class="sidebar" :class="{ open: navOpen }" :aria-label="t('common.shell.sidebar')">
      <div class="sidebar-head">
        <RouterLink :to="{ name: 'browse' }" class="brand">
          <img class="brand-mark" src="@/assets/icon-small.svg" alt="" />
          <span class="brand-name">FileAtlas</span>
        </RouterLink>
        <button type="button" class="btn btn-ghost btn-icon sidebar-close" :aria-label="t('common.shell.closeMenu')" @click="closeNav">
          <Icon name="x" />
        </button>
      </div>

      <TargetPicker v-if="state.targets.length" @change="onTarget" />

      <nav v-if="state.target" class="nav" :aria-label="t('common.shell.mainMenu')">
        <span class="nav-label">{{ t('ui.nav.heading') }}</span>
        <RouterLink v-for="n in NAV" :key="n.name" :to="{ name: n.name }" :aria-current="activeNav === n.name ? 'page' : undefined">
          <Icon :name="n.icon" />{{ t(n.label) }}
        </RouterLink>
      </nav>

      <div class="sidebar-foot">
        <Icon name="lock" :size="14" />
        <span>{{ t('ui.shell.foot') }}</span>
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
          <LanguageSelect id="language" :save="saveLanguage" />
          <span v-if="masked" class="badge-masked" :title="t('ui.shell.maskedHint')"><Icon name="eyeOff" :size="13" /><span class="hide-mobile">{{ t('ui.shell.maskedBadge') }}</span><span class="sr-only">{{ t('ui.shell.maskedMode') }}</span></span>
          <span class="badge-readonly hide-mobile"><Icon name="shield" :size="13" />{{ t('ui.readonly') }}</span>
          <span class="user" :title="t('ui.shell.user', { user: state.me?.user })">
            <span class="avatar" aria-hidden="true">{{ initial }}</span>
            <span class="user-name hide-mobile">{{ state.me?.user }}</span>
            <button type="button" class="btn btn-ghost btn-sm" @click="onLogout"><Icon name="logout" :size="14" />{{ t('ui.shell.logout') }}</button>
          </span>
        </div>
      </header>

      <main id="main" ref="mainEl" class="page" tabindex="-1">
        <div v-if="logoutError" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span><strong>{{ t('ui.shell.logoutFailed') }}</strong>{{ ' ' }}{{ logoutError }}</span></div>
        <div v-if="!state.target" class="card">
          <EmptyState icon="database" :title="t('ui.shell.noTarget')" :text="t('ui.shell.noTargetHelp')" />
        </div>
        <template v-else>
          <IndexNotice :index="state.index" />
          <RouterView v-slot="{ Component, route: r }">
            <component :is="Component" :key="`${state.target}|${r.fullPath}`" />
          </RouterView>
        </template>
      </main>
    </div>
  </div>
</template>
