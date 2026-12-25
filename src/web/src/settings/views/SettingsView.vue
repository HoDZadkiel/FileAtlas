<script setup lang="ts">
// 設定：服務使用的埠、是否開放區域網路（D48）。寫入使用者的 YAML 設定檔；由這個 App 管理的服務會重新啟動。
import { nextTick, ref, watch } from 'vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import { useLoader } from '@/composables/useLoader'
import { api, type PortInfo } from '../api'

const tick = ref(0)
const { data, error, loading, reload } = useLoader(tick, () => api.get<PortInfo>('/config/port'))
const port = ref<number | ''>('')
const busy = ref(false)
const actionError = ref<string | null>(null)
const notice = ref<string | null>(null)
watch(data, (d) => { if (d) port.value = d.port })

const askLan = ref(false)
const confirmBox = ref<HTMLElement | null>(null)

const save = (): Promise<void> => run(async () => {
  const r = await api.post<{ restarted: boolean; port: number }>('/config/port', undefined, { digest: data.value?.digest, port: port.value })
  return `已改用埠 ${r.port}。${after(r.restarted)}`
})

async function openLan(): Promise<void> {
  askLan.value = true
  await nextTick()
  confirmBox.value?.focus()
}

const setLan = (enabled: boolean): Promise<void> => run(async () => {
  const r = await api.post<{ restarted: boolean }>('/config/lan', undefined, { digest: data.value?.digest, enabled, confirm: enabled })
  return `${enabled ? '已開放區域網路的電腦連線' : '已改成只有這台電腦能連線'}。${after(r.restarted)}`
})

const after = (restarted: boolean): string => (restarted ? '服務已重新啟動，可能要等幾秒才有回應。' : '下次啟動服務時使用。')

async function run(change: () => Promise<string>): Promise<void> {
  busy.value = true
  actionError.value = notice.value = null
  try {
    notice.value = await change()
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = askLan.value = false
    tick.value += 1
  }
}
</script>

<template>
  <div class="page-head">
    <div>
      <h1>設定</h1>
      <p class="sub">這台電腦上的 FileAtlas 服務設定。</p>
    </div>
  </div>

  <LoadingBlock v-if="loading && !data" :rows="3" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <template v-else-if="data">
    <div v-if="data.reason" class="alert alert-warning" role="alert"><Icon name="alert" :size="16" /><span>{{ data.reason }}<br>設定檔：<code>{{ data.config }}</code></span></div>
    <div v-if="actionError" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ actionError }}</span></div>
    <div v-else-if="notice" class="alert alert-info" role="status"><Icon name="check" :size="16" /><span>{{ notice }}</span></div>

    <form class="card" @submit.prevent="save">
      <div class="card-head"><h2>連線</h2></div>
      <div class="card-body stack">
        <div class="field">
          <label for="service-port">服務使用的埠</label>
          <input id="service-port" v-model.number="port" type="number" class="input" min="1024" max="65535" step="1" required :disabled="busy || !data.editable" aria-describedby="service-port-help" />
          <span id="service-port-help" class="help">1024～65535，預設 8765。只有和其他程式衝突時才需要修改。</span>
        </div>
        <p class="small muted">儲存後，執行中的服務會重新啟動，進行中的掃描會中斷。以網址連線的 agent 要改用新的網址；由 agent 自行啟動 <code>fileatlas mcp</code> 的不受影響。</p>
      </div>
      <div class="card-foot form-actions">
        <button type="submit" class="btn" :disabled="busy || !data.editable || port === data.port">{{ busy ? '儲存中…' : '儲存' }}</button>
      </div>
    </form>

    <section class="card" aria-labelledby="lan-title">
      <div class="card-head"><h2 id="lan-title">從其他電腦連線</h2></div>
      <div class="card-body stack">
        <p>{{ data.lan ? '目前開放：同一個區域網路的電腦可以連線。' : '目前只有這台電腦能連線。' }}</p>
        <p class="small muted">開放後，其他電腦的 agent 可以用網址和 API key 連線，但不能開啟網頁或使用其他功能。連線設定在<RouterLink :to="{ name: 'guide' }">使用教學</RouterLink>。</p>
      </div>
      <div v-if="askLan" ref="confirmBox" class="card-foot stack-sm" role="group" aria-labelledby="lan-confirm" tabindex="-1">
        <div class="alert alert-warning">
          <Icon name="alert" :size="16" />
          <span><strong id="lan-confirm">確定要開放區域網路？</strong>連線沒有加密，同一個網路裡的人可能攔截到 API key 和檔案清單。只在家裡或辦公室等信任的網路使用，不要在公共 Wi-Fi 開放。<template v-if="data.windows"><br>Windows 詢問是否允許網路存取時，只勾選「私人網路」。</template></span>
        </div>
        <div class="form-actions">
          <button type="button" class="btn btn-secondary" :disabled="busy" @click="setLan(true)">{{ busy ? '儲存中…' : '確定開放' }}</button>
          <button type="button" class="btn" :disabled="busy" @click="askLan = false">維持只限這台電腦</button>
        </div>
      </div>
      <div v-else class="card-foot form-actions">
        <button v-if="data.lan" type="button" class="btn" :disabled="busy || !data.editable" @click="setLan(false)">{{ busy ? '儲存中…' : '改成只限這台電腦' }}</button>
        <button v-else type="button" class="btn btn-secondary" :disabled="busy || !data.editable" @click="openLan">開放區域網路</button>
      </div>
    </section>
  </template>
</template>
