<script setup lang="ts">
// 服務：常駐＝登入時自動啟動的系統服務；臨時＝由 App 啟動，閒置後自行結束（D37）。兩者互斥。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import CommandBox from '@/components/CommandBox.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import Msg from '@/components/Msg.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import { t } from '@/i18n'
import type { Label } from '@/utils/labels'
import { api, type ServiceInfo, type ServiceStatus } from '../api'
import { away } from '../away'
import ToggleSwitch from '../components/ToggleSwitch.vue'

const tick = ref(0)
const { data, error, loading, reload } = useLoader(tick, () => api.get<ServiceStatus>('/status'))
const early = ref<ServiceInfo | null>(null)
const info = computed(() => data.value ?? early.value) // 查狀態要一秒以上，先顯示不必等的部分
api.get<ServiceInfo>('/service').then((r) => (early.value = r), () => {}) // 失敗時 /status 也會失敗，由它顯示原因
const busy = ref(false)
const starting = ref<'resident' | 'ephemeral' | null>(null)
const actionError = ref<string | null>(null)

const portText = computed(() => {
  const s = data.value
  if (!s) return ''
  if (s.responding) return t('app.service.using', { port: s.port, version: s.version })
  if (s.foreign) return t('app.service.noResponse')
  if (starting.value || s.ephemeral_running) return t('app.service.starting')
  return s.resident_installed ? t('app.service.noResponse') : t('app.service.willUse', { port: s.port })
})

// Windows 工作排程器、systemd、launchd 的狀態；沒列到的原樣顯示
const RESIDENT: Record<string, string> = {
  Running: 'running', active: 'running', running: 'running', Queued: 'starting', activating: 'starting',
  Ready: 'idle', inactive: 'idle', waiting: 'idle', 'not loaded': 'idle', Disabled: 'disabled', failed: 'failed',
}
function residentStatus(raw: string): string {
  const known = RESIDENT[raw]
  return t('app.service.status', { state: known ? t(`app.service.residentState.${known}`) : raw })
}

const mode = computed<Label>(() => {
  const s = data.value
  if (!s) return { text: t('app.service.mode.checking'), tone: 'muted' }
  if (s.foreign) return { text: t('app.service.mode.foreign'), tone: 'warning' }
  if (starting.value && !s.responding) return { text: t('app.service.mode.starting'), tone: 'info' }
  if (s.resident_installed) return { text: t('app.service.mode.resident'), tone: 'success' }
  if (s.ephemeral_running && !s.responding) return { text: t('app.service.mode.ephemeralStarting'), tone: 'info' }
  if (s.ephemeral_running) return { text: t('app.service.mode.ephemeral'), tone: 'info' }
  if (s.responding) return { text: t('app.service.mode.external'), tone: 'neutral' }
  return { text: t('app.service.mode.stopped'), tone: 'muted' }
})

const endpoint = computed(() => (info.value ? `http://127.0.0.1:${info.value.port}/mcp` : ''))

const POLL_MS = 1000
const POLL_LIMIT = 15 // 啟動要求結束後最多再等幾次
const REFRESH_MS = 10_000
let left = false

/** 服務也會在畫面之外改變（閒置後結束、從 CLI 啟停），停在這一頁時定期更新。單次失敗保留目前畫面，下次再試。 */
async function refresh(): Promise<void> {
  if (!data.value || loading.value || busy.value || starting.value || document.hidden || away.value) return
  try {
    const next = await api.get<ServiceStatus>('/status')
    if (!busy.value && !starting.value) data.value = next // 等待期間按了啟動或停止：這份已經過時
  } catch {
    /* 下次再試 */
  }
}
const refresher = setInterval(refresh, REFRESH_MS)
watch(away, refresh) // 重新開啟視窗時馬上更新

onBeforeUnmount(() => {
  left = true
  clearInterval(refresher)
})

/** 啟動期間每秒更新狀態：服務一有回應畫面就變，不必等啟動要求結束。單次失敗不打斷，下一秒再試。 */
async function watchStart(mode: 'resident' | 'ephemeral', request: Promise<void>): Promise<void> {
  let done = false
  request.finally(() => (done = true))
  starting.value = mode
  for (let after = 0; after < POLL_LIMIT && !left; after += done ? 1 : 0) {
    await new Promise((r) => setTimeout(r, POLL_MS))
    try {
      data.value = await api.get<ServiceStatus>('/status')
    } catch {
      continue
    }
    if (data.value.responding || (done && !data.value.ephemeral_running && !data.value.resident_installed)) break
  }
  starting.value = null
}

async function run(path: string, params: Record<string, boolean>): Promise<void> {
  busy.value = true
  actionError.value = null
  try {
    await api.post(path, params)
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
    tick.value += 1
  }
}

function toggleEphemeral(on: boolean): void {
  const request = run('/service/ephemeral', { start: on })
  if (on) void watchStart('ephemeral', request)
}

/** 註冊完成時服務還在啟動，要過幾秒才有回應。 */
function toggleResident(on: boolean): void {
  const request = run('/service/resident', { enable: on })
  if (on) void watchStart('resident', request)
}
</script>

<template>
  <div class="page-head">
    <div>
      <h1>{{ t('app.nav.service') }}</h1>
      <p class="sub">{{ t('app.service.intro') }}</p>
    </div>
    <div class="page-head-actions">
      <button type="button" class="btn btn-ghost btn-sm" :disabled="loading" @click="reload"><Icon name="refresh" :size="14" />{{ t('app.action.refresh') }}</button>
    </div>
  </div>

  <ErrorState v-if="error" :message="error" @retry="reload" />
  <LoadingBlock v-else-if="!info" :rows="4" />
  <template v-else>
    <div v-if="actionError" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ actionError }}</span></div>

    <div v-if="info.config_error" class="alert alert-warning" role="alert"><Icon name="alert" :size="16" /><span>{{ t('app.service.configError', { error: info.config_error }) }}</span></div>

    <div v-if="info.folder_warning" class="alert alert-warning" role="alert"><Icon name="alert" :size="16" /><span>{{ info.folder_warning }}</span></div>

    <div v-if="data?.foreign" class="alert alert-warning" role="alert"><Icon name="alert" :size="16" /><span><Msg k="app.service.foreign" :params="{ port: data.port }"><template #settings="{ text }"><RouterLink :to="{ name: 'settings' }">{{ text }}</RouterLink></template><template #keys="{ text }"><RouterLink :to="{ name: 'keys' }">{{ text }}</RouterLink></template></Msg></span></div>

    <div class="kpis" :aria-busy="!data">
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="database" :size="16" /></span>{{ t('app.service.current') }}</div>
        <div class="kpi-value"><StatusChip :label="mode" size="lg" /></div>
        <div class="kpi-sub">{{ portText }}</div>
      </div>
    </div>

    <div class="grid-2">
      <section class="card">
        <div class="card-head"><h2>{{ t('app.service.resident') }}</h2><span class="meta">{{ info.platform ? t(`app.service.platform.${info.platform}`) : t('app.service.unsupported') }}</span></div>
        <div class="card-body stack-sm">
          <p class="small">{{ t('app.service.residentText') }}</p>
          <p class="small muted">{{ !data ? t('app.service.statusChecking') : data.resident === null ? t('app.service.statusOff') : residentStatus(data.resident) }}</p>
          <ToggleSwitch v-if="data" :on="data.resident_installed || starting === 'resident'" :label="t('app.service.resident')" :disabled="busy || (!data.resident_installed && (starting !== null || !data.platform || data.ephemeral_running || data.responding))" @toggle="toggleResident" />
          <p v-if="data?.ephemeral_running" class="small muted">{{ t('app.service.stopEphemeralFirst') }}</p>
          <p v-else-if="data && !data.resident_installed && data.responding" class="small muted">{{ t('app.service.externalResident') }}</p>
          <p v-else-if="data?.resident_installed && !data.responding && !starting" class="small muted"><Msg k="app.service.residentSilent"><template #settings="{ text }"><RouterLink :to="{ name: 'settings' }">{{ text }}</RouterLink></template></Msg></p>
        </div>
      </section>

      <section class="card">
        <div class="card-head"><h2>{{ t('app.service.ephemeral') }}</h2><span class="meta">{{ t('app.service.idleMeta', { count: info.idle_minutes }) }}</span></div>
        <div class="card-body stack-sm">
          <p class="small">{{ t('app.service.ephemeralText', { count: info.idle_minutes }) }}</p>
          <p class="small muted">{{ !data ? t('app.service.statusChecking') : data.ephemeral_running ? t(data.responding ? 'app.service.statusRunning' : 'app.service.statusBooting', { pid: data.ephemeral_pid }) : t(starting === 'ephemeral' ? 'app.service.statusStarting' : 'app.service.statusStopped') }}</p>
          <ToggleSwitch v-if="data" :on="data.ephemeral_running || starting === 'ephemeral'" :label="t('app.service.ephemeral')" :disabled="busy || (!data.ephemeral_running && (starting !== null || data.resident_installed || data.responding))" @toggle="toggleEphemeral" />
          <p v-if="data?.resident_installed" class="small muted">{{ t('app.service.disableResidentFirst') }}</p>
          <p v-else-if="data?.responding && !data.ephemeral_running" class="small muted">{{ t('app.service.externalEphemeral') }}</p>
        </div>
      </section>
    </div>

    <section class="card">
      <div class="card-head"><h2>{{ t('app.service.connection') }}</h2></div>
      <div class="card-body">
        <dl class="dl">
          <dt>{{ t('app.service.endpoint') }}</dt><dd class="stack-sm">
            <span v-if="info.lan_urls.length" class="muted">{{ t('app.connect.thisComputer') }}</span>
            <CommandBox :command="endpoint" config />
            <template v-if="info.lan_urls.length">
              <span class="muted">{{ t('app.service.endpointLan') }}</span>
              <CommandBox v-for="u in info.lan_urls" :key="u" :command="u" config />
            </template>
            <span><Msg k="app.service.changePort"><template #port="{ text }"><RouterLink :to="{ name: 'settings' }">{{ text }}</RouterLink></template></Msg></span>
          </dd>
          <dt>{{ t('app.service.web') }}</dt><dd class="stack-sm">
            <span class="muted">{{ t('app.service.webText') }}</span>
            <div class="row"><button type="button" class="btn btn-secondary btn-sm" :disabled="busy || !data?.responding" @click="run('/open-web', {})">{{ t('app.service.webOpen') }}</button><span v-if="data && !data.responding" class="small muted">{{ t('app.service.webNeedsService') }}</span></div>
          </dd>
          <dt>{{ t('app.service.configFile') }}</dt><dd><code class="path">{{ info.config }}</code></dd>
          <dt>{{ t('app.service.user') }}</dt><dd>{{ info.user }}</dd>
        </dl>
      </div>
    </section>
  </template>
</template>
