<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { t } from '@/i18n'
import AppShell from '@/components/AppShell.vue'
import { useSession } from '@/composables/useSession'
import LoginView from '@/views/LoginView.vue'

const { state, load } = useSession()
const bootError = ref<string | null>(null)

async function boot(): Promise<void> {
  bootError.value = null
  try {
    await load()
  } catch (err) {
    bootError.value = err instanceof Error ? err.message : String(err)
  }
}

onMounted(boot)
</script>

<template>
  <LoginView v-if="state.phase === 'login'" />
  <AppShell v-else-if="state.phase === 'ready'" />
  <div v-else-if="bootError" class="boot">
    <div class="card login-card">
      <p class="empty-title">{{ t('ui.cannotConnect') }}</p>
      <p class="small muted" role="alert">{{ bootError }}</p>
      <button type="button" class="btn" @click="boot">{{ t('common.retry') }}</button>
    </div>
  </div>
  <div v-else class="boot" role="status"><span class="spinner" aria-hidden="true"></span><span class="sr-only">{{ t('common.loading') }}</span></div>
</template>
