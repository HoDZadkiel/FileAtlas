<script setup lang="ts">
import { nextTick, onMounted, ref } from 'vue'
import { t } from '@/i18n'
import Icon from '@/components/Icon.vue'
import LanguageSelect from '@/components/LanguageSelect.vue'
import Msg from '@/components/Msg.vue'
import { useSession } from '@/composables/useSession'
import { saveLanguage } from '@/language'

const { state, login } = useSession()
const username = ref('')
const password = ref('')
const busy = ref(false)
const notice = ref<string | null>(state.loginMessage) // 已登出、逾時：說明而不是錯誤
const error = ref<string | null>(null)
const userInput = ref<HTMLInputElement | null>(null)

document.title = `${t('ui.login.title')} · FileAtlas` // 登出後不能留著上一頁的標題
onMounted(() => nextTick(() => userInput.value?.focus()))

async function submit(): Promise<void> {
  busy.value = true
  error.value = null
  notice.value = null
  try {
    await login(username.value, password.value)
    password.value = ''
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="login-page">
    <form class="card login-card" novalidate @submit.prevent="submit">
      <div class="login-head">
        <div class="row">
          <img class="brand-mark" src="@/assets/icon-small.svg" alt="" />
          <span class="brand-name">FileAtlas</span>
          <span class="badge-readonly"><Icon name="shield" :size="13" />{{ t('ui.readonly') }}</span>
          <LanguageSelect id="language" :save="saveLanguage" />
        </div>
        <h1>{{ t('ui.login.title') }}</h1>
        <p class="small muted">{{ t('ui.login.intro') }}</p>
      </div>

      <div class="field">
        <label for="username">{{ t('ui.login.username') }}</label>
        <input id="username" ref="userInput" v-model="username" class="input" name="username" type="text" autocomplete="username" required />
      </div>
      <div class="field">
        <label for="password">{{ t('ui.login.password') }}</label>
        <input id="password" v-model="password" class="input" name="password" type="password" autocomplete="current-password" required />
      </div>

      <div v-if="notice" class="alert alert-neutral" role="status"><Icon name="info" :size="16" /><span>{{ notice }}</span></div>
      <div v-if="error" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ error }}</span></div>

      <button class="btn btn-block" type="submit" :disabled="busy || !username || !password">
        <span v-if="busy" class="spinner" aria-hidden="true"></span>
        {{ busy ? t('ui.login.busy') : t('ui.login.submit') }}
      </button>

      <p class="login-foot">
        <Msg k="ui.login.foot" />
      </p>
    </form>
  </main>
</template>
