<script setup lang="ts">
// 版本與更新（D58）：按下按鈕才連線；下載進度由後端的狀態決定，畫面每秒詢問一次。
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { t } from '@/i18n'
import Icon from '@/components/Icon.vue'
import { formatBytes } from '@/utils/format'
import { api, type UpdateState } from '../api'

const state = ref<UpdateState | null>(null)
const busy = ref(false)
const asking = ref(false)
const error = ref<string | null>(null)
const askBox = ref<HTMLElement | null>(null)
let timer: ReturnType<typeof setTimeout> | undefined
let left = false

const working = computed(() => state.value?.phase === 'downloading' || state.value?.phase === 'installing')
const size = computed(() => formatBytes(state.value?.size))

function show(next: UpdateState): void {
  if (left) return
  state.value = next
  clearTimeout(timer)
  if (working.value) timer = setTimeout(poll, 1000)
}

async function poll(): Promise<void> {
  try {
    show(await api.get<UpdateState>('/update'))
  } catch {
    // 安裝程式正在關閉 FileAtlas：畫面停在「正在安裝」，等視窗自己關閉
  }
}

async function run(call: () => Promise<UpdateState | void>): Promise<void> {
  busy.value = true
  error.value = null
  try {
    const next = await call()
    if (next) show(next)
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = asking.value = false
  }
}

const check = (): Promise<void> => run(() => api.post<UpdateState>('/update/check'))
const install = (): Promise<void> => run(() => api.post<UpdateState>('/update/install', undefined, { version: state.value?.latest, confirm: true }))
const openPage = (): Promise<void> => run(async () => { await api.post('/update/page') })

async function ask(): Promise<void> {
  asking.value = true
  await nextTick()
  askBox.value?.focus()
}

onMounted(poll)
onBeforeUnmount(() => {
  left = true
  clearTimeout(timer)
})
</script>

<template>
  <section v-if="state?.current" class="card" aria-labelledby="update-title">
    <div class="card-head"><h2 id="update-title">{{ t('app.update.title') }}</h2></div>
    <div class="card-body stack-sm">
      <p>{{ t('app.update.current', { version: state.current }) }}</p>
      <div v-if="error || state.error" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ error || state.error }}</span></div>
      <template v-if="working">
        <p role="status">{{ state.phase === 'installing' ? t('app.update.installing') : t('app.update.downloading', { done: formatBytes(state.done), size }) }}</p>
        <progress class="progress" :max="state.size || undefined" :value="state.phase === 'downloading' && state.size ? state.done : undefined" aria-labelledby="update-title" />
      </template>
      <p v-else-if="state.newer" role="status"><strong>{{ t('app.update.newer', { version: state.latest ?? '' }) }}</strong></p>
      <p v-else-if="state.phase === 'checked'" role="status">{{ t(state.latest ? 'app.update.upToDate' : 'app.update.none') }}</p>
      <p v-if="state.newer && !state.installed" class="small muted">{{ t('app.update.manual') }}</p>
      <p v-else-if="state.newer && !state.available" class="small muted">{{ t('app.update.noFile') }}</p>
      <p class="small muted">{{ t('app.update.note') }}</p>
    </div>
    <div v-if="asking" ref="askBox" class="card-foot stack-sm" role="group" aria-labelledby="update-ask" tabindex="-1">
      <div class="alert alert-warning">
        <Icon name="alert" :size="16" />
        <span><strong id="update-ask">{{ t('app.update.ask', { version: state.latest ?? '' }) }}</strong> {{ t('app.update.risk', { size }) }} {{ t('app.update.agents') }}</span>
      </div>
      <div class="form-actions">
        <button type="button" class="btn btn-upgrade" :disabled="busy" @click="install">{{ t('app.update.confirm') }}</button>
        <button type="button" class="btn btn-secondary" :disabled="busy" @click="asking = false">{{ t('app.update.cancel') }}</button>
      </div>
    </div>
    <div v-else-if="!working" class="card-foot form-actions">
      <button v-if="state.newer && state.installed && state.available" type="button" class="btn btn-upgrade" :disabled="busy" @click="ask">{{ t('app.update.install') }}</button>
      <button v-else-if="state.newer" type="button" class="btn" :disabled="busy" @click="openPage">{{ t('app.update.page') }}</button>
      <button type="button" class="btn btn-secondary" :disabled="busy" @click="check">{{ busy ? t('app.update.checking') : t('app.update.check') }}</button>
    </div>
  </section>
</template>
