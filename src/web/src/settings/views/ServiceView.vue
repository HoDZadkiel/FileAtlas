<script setup lang="ts">
// 服務：常駐＝登入時自動啟動的系統服務；臨時＝由 App 啟動，閒置後自行結束（D37）。兩者互斥。
import { computed, onBeforeUnmount, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import type { Label } from '@/utils/labels'
import { api, type ServiceStatus } from '../api'

const tick = ref(0)
const { data, error, loading, reload } = useLoader(tick, () => api.get<ServiceStatus>('/status'))
const busy = ref(false)
const starting = ref(false)
const actionError = ref<string | null>(null)

const PLATFORM: Record<string, string> = { windows: 'Windows 工作排程器', macos: 'macOS LaunchAgent', linux: 'systemd 使用者服務' }

const portText = computed(() => {
  const s = data.value
  if (!s) return ''
  if (s.responding) return `服務正在使用埠 ${s.port}（版本 ${s.version}）`
  if (starting.value || s.ephemeral_running) return '啟動中，還沒有回應'
  return s.resident_installed ? '服務沒有回應' : `啟動後會使用埠 ${s.port}`
})

const mode = computed<Label>(() => {
  const s = data.value
  if (!s) return { text: '—', tone: 'muted' }
  if (starting.value && !s.responding) return { text: '啟動中', tone: 'info' }
  if (s.resident_installed) return { text: '常駐', tone: 'success' }
  if (s.ephemeral_running && !s.responding) return { text: '臨時（啟動中）', tone: 'info' }
  if (s.ephemeral_running) return { text: '臨時（閒置後結束）', tone: 'info' }
  if (s.responding) return { text: '執行中（不是這個 App 啟動的）', tone: 'neutral' }
  return { text: '未執行', tone: 'muted' }
})

const endpoint = computed(() => (data.value ? `http://127.0.0.1:${data.value.port}/mcp` : ''))

const POLL_MS = 1000
const POLL_LIMIT = 15 // 啟動要求結束後最多再等幾次
const REFRESH_MS = 10_000
let left = false

/** 服務也會在畫面之外改變（閒置後結束、從 CLI 啟停），停在這一頁時定期更新。單次失敗保留目前畫面，下次再試。 */
const refresher = setInterval(async () => {
  if (!data.value || loading.value || busy.value || starting.value || document.hidden) return
  try {
    const next = await api.get<ServiceStatus>('/status')
    if (!busy.value && !starting.value) data.value = next // 等待期間按了啟動或停止：這份已經過時
  } catch {
    /* 下次再試 */
  }
}, REFRESH_MS)

onBeforeUnmount(() => {
  left = true
  clearInterval(refresher)
})

/** 啟動期間每秒更新狀態：服務一有回應畫面就變，不必等啟動要求結束。單次失敗不打斷，下一秒再試。 */
async function watchStart(request: Promise<void>): Promise<void> {
  let done = false
  request.finally(() => (done = true))
  starting.value = true
  for (let after = 0; after < POLL_LIMIT && !left; after += done ? 1 : 0) {
    await new Promise((r) => setTimeout(r, POLL_MS))
    try {
      data.value = await api.get<ServiceStatus>('/status')
    } catch {
      continue
    }
    if (data.value.responding || (done && !data.value.ephemeral_running && !data.value.resident_installed)) break
  }
  starting.value = false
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

function startEphemeral(): void {
  void watchStart(run('/service/ephemeral', { start: true }))
}

/** 註冊完成時服務還在啟動，要過幾秒才有回應。 */
function enableResident(): void {
  void watchStart(run('/service/resident', { enable: true }))
}
</script>

<template>
  <div class="page-head">
    <div>
      <h1>服務</h1>
      <p class="sub">agent 透過這個服務查詢索引、提出 Plan。常駐與臨時只能擇一。</p>
    </div>
    <div class="page-head-actions">
      <button type="button" class="btn btn-ghost btn-sm" :disabled="loading" @click="reload"><Icon name="refresh" :size="14" />重新整理</button>
    </div>
  </div>

  <LoadingBlock v-if="loading && !data" :rows="4" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <template v-else-if="data">
    <div v-if="actionError" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ actionError }}</span></div>

    <div v-if="data.config_error" class="alert alert-warning" role="alert"><Icon name="alert" :size="16" /><span>{{ data.config_error }}。執行中的服務仍使用先前的設定；重新啟動前請先修正設定檔。</span></div>

    <div class="kpis">
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="database" :size="16" /></span>目前模式</div>
        <div class="kpi-value"><StatusChip :label="mode" size="lg" /></div>
        <div class="kpi-sub">{{ portText }}</div>
      </div>
    </div>

    <div class="grid-2">
      <section class="card">
        <div class="card-head"><h2>常駐</h2><span class="meta">{{ data.platform ? PLATFORM[data.platform] : '此平台不支援' }}</span></div>
        <div class="card-body stack-sm">
          <p class="small">登入後自動啟動並一直執行：排程掃描照常進行，agent 隨時可以連線。</p>
          <p class="small muted">狀態：{{ data.resident ?? '沒有安裝' }}</p>
          <div class="form-actions">
            <button v-if="!data.resident_installed" type="button" class="btn" :disabled="busy || starting || !data.platform || data.ephemeral_running || data.responding" @click="enableResident">啟用常駐</button>
            <button v-else type="button" class="btn btn-secondary" :disabled="busy" @click="run('/service/resident', { enable: false })">停用常駐</button>
          </div>
          <p v-if="data.ephemeral_running" class="small muted">臨時服務正在執行；要改用常駐，請先停止它。</p>
          <p v-else-if="!data.resident_installed && data.responding" class="small muted">另一個 FileAtlas 服務正在執行，不是從這個 App 啟動的；請先停止它，再啟用常駐。</p>
          <p v-else-if="data.resident_installed && !data.responding && !starting" class="small muted">已啟用常駐，但服務沒有回應。請停用後再啟用一次；仍然不行時，到<RouterLink :to="{ name: 'settings' }">設定</RouterLink>換一個埠。</p>
        </div>
      </section>

      <section class="card">
        <div class="card-head"><h2>臨時</h2><span class="meta">閒置 {{ data.idle_minutes }} 分鐘後結束</span></div>
        <div class="card-body stack-sm">
          <p class="small">需要時才啟動：{{ data.idle_minutes }} 分鐘沒有 agent 呼叫、也沒有待處理的掃描或 Plan 就自行結束；不跑排程掃描。</p>
          <p class="small muted">狀態：{{ data.ephemeral_running ? `${data.responding ? '執行中' : '啟動中，還沒有回應'}（pid ${data.ephemeral_pid}）` : starting && !data.resident_installed ? '啟動中' : '未執行' }}</p>
          <div class="form-actions">
            <button v-if="!data.ephemeral_running" type="button" class="btn" :disabled="busy || starting || data.resident_installed || data.responding" @click="startEphemeral">{{ starting && !data.resident_installed ? '啟動中…' : '啟動臨時服務' }}</button>
            <button v-else type="button" class="btn btn-secondary" :disabled="busy" @click="run('/service/ephemeral', { start: false })">停止</button>
          </div>
          <p v-if="data.resident_installed" class="small muted">已啟用常駐；要改用臨時，請先停用常駐。</p>
          <p v-else-if="data.responding && !data.ephemeral_running" class="small muted">另一個 FileAtlas 服務正在執行，不是從這個 App 啟動的；請先停止它，再啟動臨時服務。</p>
        </div>
      </section>
    </div>

    <section class="card">
      <div class="card-head"><h2>連線資訊</h2></div>
      <div class="card-body">
        <dl class="dl">
          <dt>MCP 端點</dt><dd><code class="path">{{ endpoint }}</code>（<RouterLink :to="{ name: 'settings' }">修改埠</RouterLink>）</dd>
          <dt>設定檔</dt><dd><code class="path">{{ data.config }}</code></dd>
          <dt>使用者</dt><dd>{{ data.user }}</dd>
        </dl>
      </div>
    </section>
  </template>
</template>
