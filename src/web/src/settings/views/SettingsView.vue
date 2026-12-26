<script setup lang="ts">
// 設定：介面語言、服務使用的埠、執行計畫前是否先問（D55）、是否開放區域網路（D48）。語言以外都寫入使用者的 YAML 設定檔；由這個 App 管理的服務會重新啟動。
import { nextTick, ref, watch } from 'vue'
import { t } from '@/i18n'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LanguageSelect from '@/components/LanguageSelect.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import Msg from '@/components/Msg.vue'
import { useLoader } from '@/composables/useLoader'
import { api, type PortInfo } from '../api'
import ToggleSwitch from '../components/ToggleSwitch.vue'

const tick = ref(0)
const { data, error, loading, reload } = useLoader(tick, () => api.get<PortInfo>('/config/port'))
const port = ref<number | ''>('')
const busy = ref(false)
const actionError = ref<string | null>(null)
const notice = ref<string | null>(null)
watch(data, (d) => { if (d) port.value = d.port })

const askLan = ref(false)
const askOff = ref(false)
const offBox = ref<HTMLElement | null>(null)
const confirmBox = ref<HTMLElement | null>(null)

const save = (): Promise<void> => run(async () => {
  const r = await api.post<{ restarted: boolean; port: number }>('/config/port', undefined, { digest: data.value?.digest, port: port.value })
  return t('app.settings.portSaved', { port: r.port, after: after(r.restarted) })
})

async function openLan(): Promise<void> {
  askLan.value = true
  await nextTick()
  confirmBox.value?.focus()
}

const setLan = (enabled: boolean): Promise<void> => run(async () => {
  const r = await api.post<{ restarted: boolean }>('/config/lan', undefined, { digest: data.value?.digest, enabled, confirm: enabled })
  return t(enabled ? 'app.settings.lanOpened' : 'app.settings.lanClosed', { after: after(r.restarted) })
})

async function openOff(): Promise<void> {
  askOff.value = true
  await nextTick()
  offBox.value?.focus()
}

const setAsk = (ask: boolean): Promise<void> => run(async () => {
  await api.post('/config/ask', undefined, { digest: data.value?.digest, ask, confirm: !ask })
  return t(ask ? 'app.settings.askTurnedOn' : 'app.settings.askTurnedOff')
})

const after = (restarted: boolean): string => t(restarted ? 'app.settings.restarted' : 'app.settings.nextStart')
const saveLanguage = (language: string): Promise<unknown> => api.post('/language', undefined, { language })

async function run(change: () => Promise<string>): Promise<void> {
  busy.value = true
  actionError.value = notice.value = null
  try {
    notice.value = await change()
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = askLan.value = askOff.value = false
    tick.value += 1
  }
}
</script>

<template>
  <div class="page-head">
    <div>
      <h1>{{ t('app.nav.settings') }}</h1>
      <p class="sub">{{ t('app.settings.intro') }}</p>
    </div>
  </div>

  <LoadingBlock v-if="loading && !data" :rows="3" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <template v-else-if="data">
    <div v-if="data.reason" class="alert alert-warning" role="alert"><Icon name="alert" :size="16" /><span>{{ data.reason }}<br>{{ t('app.settings.configFile') }}<code>{{ data.config }}</code></span></div>
    <div v-if="actionError" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ actionError }}</span></div>
    <div v-else-if="notice" class="alert alert-info" role="status"><Icon name="check" :size="16" /><span>{{ notice }}</span></div>

    <section class="card">
      <div class="card-body field">
        <label for="language">{{ t('app.settings.language') }}</label>
        <LanguageSelect id="language" :save="saveLanguage" />
        <span class="help">{{ t('app.settings.languageHelp') }}</span>
      </div>
    </section>

    <form class="card" @submit.prevent="save">
      <div class="card-head"><h2>{{ t('app.settings.connection') }}</h2></div>
      <div class="card-body stack">
        <div class="field">
          <label for="service-port">{{ t('app.settings.port') }}</label>
          <input id="service-port" v-model.number="port" type="number" class="input" min="1024" max="65535" step="1" required :disabled="busy || !data.editable" aria-describedby="service-port-help" />
          <span id="service-port-help" class="help">{{ t('app.settings.portHelp') }}</span>
        </div>
        <p class="small muted"><Msg k="app.settings.portNote" /></p>
      </div>
      <div class="card-foot form-actions">
        <button type="submit" class="btn" :disabled="busy || !data.editable || port === data.port">{{ busy ? t('app.saving') : t('app.save') }}</button>
      </div>
    </form>

    <section class="card" aria-labelledby="ask-title">
      <div class="card-head"><h2 id="ask-title">{{ t('app.settings.ask') }}</h2></div>
      <div class="card-body stack">
        <ToggleSwitch :on="data.ask" :label="t('app.settings.ask')" :disabled="busy || askOff || !data.editable" @toggle="(on) => (on ? setAsk(true) : openOff())" />
        <p>{{ t(data.ask ? 'app.settings.askOn' : 'app.settings.askOff') }}</p>
        <p class="small muted">{{ t('app.settings.askNote') }}</p>
      </div>
      <div v-if="askOff" ref="offBox" class="card-foot stack-sm" role="group" aria-labelledby="ask-confirm" tabindex="-1">
        <div class="alert alert-warning">
          <Icon name="alert" :size="16" />
          <span><strong id="ask-confirm">{{ t('app.settings.askAsk') }}</strong> {{ t('app.settings.askRisk') }}</span>
        </div>
        <div class="form-actions">
          <button type="button" class="btn btn-secondary" :disabled="busy" @click="setAsk(false)">{{ busy ? t('app.saving') : t('app.settings.askConfirm') }}</button>
          <button type="button" class="btn" :disabled="busy" @click="askOff = false">{{ t('app.settings.askCancel') }}</button>
        </div>
      </div>
    </section>

    <section class="card" aria-labelledby="lan-title">
      <div class="card-head"><h2 id="lan-title">{{ t('app.settings.lan') }}</h2></div>
      <div class="card-body stack">
        <ToggleSwitch :on="data.lan" :label="t('app.settings.lan')" :disabled="busy || askLan || !data.editable" @toggle="(on) => (on ? openLan() : setLan(false))" />
        <p>{{ t(data.lan ? 'app.settings.lanOn' : 'app.settings.lanOff') }}</p>
        <p class="small muted"><Msg k="app.settings.lanNote"><template #guide="{ text }"><RouterLink :to="{ name: 'guide' }">{{ text }}</RouterLink></template></Msg></p>
      </div>
      <div v-if="askLan" ref="confirmBox" class="card-foot stack-sm" role="group" aria-labelledby="lan-confirm" tabindex="-1">
        <div class="alert alert-warning">
          <Icon name="alert" :size="16" />
          <span><strong id="lan-confirm">{{ t('app.settings.lanAsk') }}</strong> {{ t('app.settings.lanRisk') }}<template v-if="data.windows"><br>{{ t('app.settings.lanWindows') }}</template></span>
        </div>
        <div class="form-actions">
          <button type="button" class="btn btn-secondary" :disabled="busy" @click="setLan(true)">{{ busy ? t('app.saving') : t('app.settings.lanConfirm') }}</button>
          <button type="button" class="btn" :disabled="busy" @click="askLan = false">{{ t('app.settings.lanCancel') }}</button>
        </div>
      </div>
    </section>
  </template>
</template>
