<script setup lang="ts">
// 設定：服務使用的埠。寫入使用者的 YAML 設定檔；由這個 App 管理的服務會重新啟動。
import { ref, watch } from 'vue'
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

async function save(): Promise<void> {
  busy.value = true
  actionError.value = notice.value = null
  try {
    const r = await api.post<{ restarted: boolean; port: number }>('/config/port', undefined, { digest: data.value?.digest, port: port.value })
    notice.value = `已改用埠 ${r.port}。${r.restarted ? '服務已重新啟動，可能要等幾秒才有回應。' : '下次啟動服務時使用。'}`
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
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
  </template>
</template>
