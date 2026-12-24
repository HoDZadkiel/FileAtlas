<script setup lang="ts">
import { nextTick, onMounted, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import { useSession } from '@/composables/useSession'

const { state, login } = useSession()
const username = ref('')
const password = ref('')
const busy = ref(false)
const notice = ref<string | null>(state.loginMessage) // 已登出、逾時：說明而不是錯誤
const error = ref<string | null>(null)
const userInput = ref<HTMLInputElement | null>(null)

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
          <span class="badge-readonly"><Icon name="shield" :size="13" />唯讀</span>
        </div>
        <h1>登入</h1>
        <p class="small muted">瀏覽目錄索引、變更歷史與 agent 提出的 Plan。</p>
      </div>

      <div class="field">
        <label for="username">帳號</label>
        <input id="username" ref="userInput" v-model="username" class="input" name="username" type="text" autocomplete="username" required />
      </div>
      <div class="field">
        <label for="password">密碼</label>
        <input id="password" v-model="password" class="input" name="password" type="password" autocomplete="current-password" required />
      </div>

      <div v-if="notice" class="alert alert-neutral" role="status"><Icon name="info" :size="16" /><span>{{ notice }}</span></div>
      <div v-if="error" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ error }}</span></div>

      <button class="btn btn-block" type="submit" :disabled="busy || !username || !password">
        <span v-if="busy" class="spinner" aria-hidden="true"></span>
        {{ busy ? '登入中…' : '登入' }}
      </button>

      <p class="login-foot">
        帳號由管理員在主機上建立（<code>fileatlas user add</code>），網頁上沒有註冊或忘記密碼功能。閒置一段時間會自動登出；連續輸入錯誤會暫停登入一段時間。
      </p>
    </form>
  </main>
</template>
