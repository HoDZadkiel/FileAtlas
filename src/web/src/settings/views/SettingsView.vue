<script setup lang="ts">
// 設定：介面語言、登入時自動啟動（與「服務」頁的常駐相同）、埠、執行計畫前是否先問（D55）、區域網路（D48）與服務的其他設定（D53）。
// 語言與自動啟動以外都寫入使用者的 YAML 設定檔；埠、區域網路與其他設定修改後，由這個 App 管理的服務會重新啟動。
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { t } from '@/i18n'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LanguageSelect from '@/components/LanguageSelect.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import Msg from '@/components/Msg.vue'
import { HttpError } from '@/api/client'
import { useLoader } from '@/composables/useLoader'
import { api, type GeneralSettings, type PortInfo, type ServiceStatus } from '../api'
import { away } from '../away'
import { changed } from '../options'
import ToggleSwitch from '../components/ToggleSwitch.vue'
import UpdateCard from '../components/UpdateCard.vue'

const tick = ref(0)
const { data, error, loading, reload } = useLoader(tick, () => api.get<PortInfo>('/config/port'))
const port = ref<number | ''>('')
const busy = ref(false)
const actionError = ref<string | null>(null)
const notice = ref<string | null>(null)
watch(away, () => (notice.value = null)) // 視窗關掉再開：上一次的結果已經過時
watch(data, (d) => { if (d) port.value = d.port })

const copy = (s: GeneralSettings): GeneralSettings => JSON.parse(JSON.stringify(s))
const general = ref<GeneralSettings | null>(null)
const same = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b)
watch(data, (now, old) => { // 改了別的項目也會重新載入：填到一半的內容要留著
  if (now && !(general.value && old && same(now.settings, old.settings))) general.value = copy(now.settings)
})
const askGeneral = ref<string | null>(null)
const generalBox = ref<HTMLElement | null>(null)
watch(general, () => (askGeneral.value = null), { deep: true })

async function saveGeneral(confirm: boolean): Promise<void> {
  if (!data.value || !general.value) return
  const body = { digest: data.value.digest, confirm, ...changed(data.value.settings, general.value) }
  let question: string | null = null
  await run(async () => {
    try {
      const r = await api.post<{ restarted: boolean }>('/config/settings', undefined, body)
      return t('app.settings.generalSaved', { after: after(r.restarted) })
    } catch (err) {
      if (!(err instanceof HttpError && err.status === 428)) throw err
      question = err.message
      return null
    }
  })
  askGeneral.value = question
  await nextTick()
  generalBox.value?.focus()
}

/** 收合起來的欄位填錯時，瀏覽器無法指出位置，按儲存會像沒有反應。 */
function reveal(ev: Event): void {
  const box = (ev.target as HTMLElement).closest('details')
  if (box) box.open = true
}

// 自動啟動的狀態要問作業系統，比較慢，所以另外載入，不擋其他設定
const service = ref<ServiceStatus | null>(null)
let left = false
onBeforeUnmount(() => (left = true))
async function checkService(): Promise<void> {
  try {
    const s = await api.get<ServiceStatus>('/status')
    if (!left) service.value = s
  } catch {
    service.value = null // 不知道就不讓使用者切換
  }
}
watch(tick, checkService, { immediate: true })
const setAutostart = (enable: boolean): Promise<void> => run(async () => {
  await api.post('/service/resident', { enable })
  await checkService()
  return t(enable ? 'app.settings.autostartOn' : 'app.settings.autostartOff')
})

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

async function run(change: () => Promise<string | null>): Promise<void> {
  busy.value = true
  actionError.value = notice.value = null
  try {
    notice.value = await change()
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = askLan.value = askOff.value = false
    tick.value += 1
    await nextTick() // 從頁尾的表單儲存時，結果在畫面外
    document.getElementById('settings-result')?.scrollIntoView({ block: 'center' })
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
    <div v-if="data.unknown" class="alert alert-warning" role="alert"><Icon name="alert" :size="16" /><span>{{ data.unknown }}<br>{{ t('app.settings.configFile') }}<code>{{ data.config }}</code></span></div>
    <div v-if="actionError" id="settings-result" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ actionError }}</span></div>
    <div v-else-if="notice" id="settings-result" class="alert alert-info" role="status"><Icon name="check" :size="16" /><span>{{ notice }}</span></div>

    <section class="card">
      <div class="card-body field">
        <label for="language">{{ t('app.settings.language') }}</label>
        <LanguageSelect id="language" :save="saveLanguage" />
        <span class="help">{{ t('app.settings.languageHelp') }}</span>
      </div>
    </section>

    <UpdateCard />

    <section class="card" aria-labelledby="autostart-title">
      <div class="card-head"><h2 id="autostart-title">{{ t('app.settings.autostart') }}</h2></div>
      <div class="card-body stack-sm">
        <ToggleSwitch :on="service?.resident_installed ?? false" :label="t('app.settings.autostart')" :disabled="busy || !service || (!service.resident_installed && (!service.platform || service.ephemeral_running || service.responding))" @toggle="setAutostart" />
        <p class="small muted"><Msg k="app.settings.autostartHelp"><template #service="{ text }"><RouterLink :to="{ name: 'service' }">{{ text }}</RouterLink></template></Msg></p>
        <p v-if="service && !service.platform" class="small muted">{{ t('app.service.unsupported') }}</p>
        <p v-else-if="service?.ephemeral_running" class="small muted">{{ t('app.service.stopEphemeralFirst') }}</p>
        <p v-else-if="service && !service.resident_installed && service.responding" class="small muted">{{ t('app.service.externalResident') }}</p>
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

    <form v-if="general" class="card" @submit.prevent="saveGeneral(false)" @invalid.capture="reveal">
      <div class="card-head"><h2>{{ t('app.settings.general') }}</h2></div>
      <div class="card-body stack">
        <div class="form-grid">
          <div class="field">
            <label for="idle">{{ t('app.settings.idle') }}</label>
            <input id="idle" v-model="general.ephemeral_idle_minutes" type="number" class="input" min="0.1" max="1440" step="any" required :disabled="busy || !data.editable" aria-describedby="idle-help" />
            <span id="idle-help" class="help">{{ t('app.settings.idleHelp') }}</span>
          </div>
          <div class="field">
            <label for="audit-days">{{ t('app.settings.auditDays') }}</label>
            <input id="audit-days" v-model="general.audit_days" type="number" class="input" min="0" max="36500" step="1" required :disabled="busy || !data.editable" aria-describedby="audit-days-help" />
            <span id="audit-days-help" class="help">{{ t('app.settings.auditDaysHelp') }}</span>
          </div>
        </div>
        <fieldset class="stack-sm">
          <legend class="label">{{ t('app.settings.web') }}</legend>
          <div class="form-grid">
            <div class="field">
              <label for="web-idle">{{ t('app.settings.webIdle') }}</label>
              <input id="web-idle" v-model="general.web.idle_minutes" type="number" class="input" min="1" max="1440" step="1" required :disabled="busy || !data.editable" />
            </div>
            <div class="field">
              <label for="web-session">{{ t('app.settings.webSession') }}</label>
              <input id="web-session" v-model="general.web.max_session_hours" type="number" class="input" min="1" max="720" step="1" required :disabled="busy || !data.editable" />
            </div>
            <div class="field">
              <label for="web-failed">{{ t('app.settings.webFailed') }}</label>
              <input id="web-failed" v-model="general.web.max_failed_logins" type="number" class="input" min="1" max="20" step="1" required :disabled="busy || !data.editable" />
            </div>
            <div class="field">
              <label for="web-lockout">{{ t('app.settings.webLockout') }}</label>
              <input id="web-lockout" v-model="general.web.lockout_minutes" type="number" class="input" min="1" max="1440" step="1" required :disabled="busy || !data.editable" />
            </div>
          </div>
          <div class="field">
            <label for="web-cookie">{{ t('app.settings.cookie') }}</label>
            <select id="web-cookie" v-model="general.web.secure_cookie" class="select" :disabled="busy || !data.editable" aria-describedby="web-cookie-help">
              <option value="auto">{{ t('app.settings.cookieAuto') }}</option>
              <option :value="true">{{ t('app.settings.cookieOn') }}</option>
              <option :value="false">{{ t('app.settings.cookieOff') }}</option>
            </select>
            <span id="web-cookie-help" class="help">{{ t('app.settings.cookieHelp') }}</span>
          </div>
        </fieldset>
        <details class="more">
          <summary>{{ t('app.settings.advanced') }}</summary>
          <div class="form-grid">
            <div class="field">
              <label for="log-level">{{ t('app.settings.logLevel') }}</label>
              <select id="log-level" v-model="general.log.level" class="select" :disabled="busy || !data.editable">
                <option v-for="level in ['DEBUG', 'INFO', 'WARNING', 'ERROR']" :key="level" :value="level">{{ level }}</option>
              </select>
            </div>
            <div class="field">
              <label for="log-format">{{ t('app.settings.logFormat') }}</label>
              <select id="log-format" v-model="general.log.format" class="select" :disabled="busy || !data.editable">
                <option value="text">{{ t('app.settings.logText') }}</option>
                <option value="json">JSON</option>
              </select>
            </div>
            <div class="field">
              <label for="workers">{{ t('app.settings.workers') }}</label>
              <input id="workers" v-model="general.extract_workers" type="number" class="input" min="1" max="64" step="1" required :disabled="busy || !data.editable" aria-describedby="workers-help" />
              <span id="workers-help" class="help">{{ t('app.settings.workersHelp') }}</span>
            </div>
            <div class="field">
              <label for="batch">{{ t('app.settings.batch') }}</label>
              <input id="batch" v-model="general.extract_batch" type="number" class="input" min="1" max="10000" step="1" required :disabled="busy || !data.editable" aria-describedby="batch-help" />
              <span id="batch-help" class="help">{{ t('app.settings.batchHelp') }}</span>
            </div>
            <div class="field">
              <label for="batch-dirs">{{ t('app.settings.batchDirs') }}</label>
              <input id="batch-dirs" v-model="general.batch_dirs" type="number" class="input" min="1" max="10000" step="1" required :disabled="busy || !data.editable" aria-describedby="batch-dirs-help" />
              <span id="batch-dirs-help" class="help">{{ t('app.settings.batchDirsHelp') }}</span>
            </div>
            <div class="field">
              <label for="mtime">{{ t('app.settings.mtime') }}</label>
              <input id="mtime" v-model="general.mtime_granularity_s" type="number" class="input" min="0" max="3600" step="any" required :disabled="busy || !data.editable" aria-describedby="mtime-help" />
              <span id="mtime-help" class="help">{{ t('app.settings.mtimeHelp') }}</span>
            </div>
          </div>
        </details>
        <p class="small muted">{{ t('app.settings.generalNote') }}</p>
      </div>
      <div v-if="askGeneral" ref="generalBox" class="card-foot stack-sm" role="group" aria-labelledby="general-confirm" tabindex="-1">
        <div class="alert alert-warning">
          <Icon name="alert" :size="16" />
          <span><strong id="general-confirm">{{ t('app.settings.generalAsk') }}</strong> {{ askGeneral }}</span>
        </div>
        <div class="form-actions">
          <button type="button" class="btn btn-secondary" :disabled="busy" @click="saveGeneral(true)">{{ busy ? t('app.saving') : t('app.settings.generalConfirm') }}</button>
          <button type="button" class="btn" :disabled="busy" @click="askGeneral = null">{{ t('app.action.backToEdit') }}</button>
        </div>
      </div>
      <div v-else class="card-foot form-actions">
        <button type="submit" class="btn" :disabled="busy || !data.editable || same(general, data.settings)">{{ busy ? t('app.saving') : t('app.save') }}</button>
      </div>
    </form>
  </template>
</template>
