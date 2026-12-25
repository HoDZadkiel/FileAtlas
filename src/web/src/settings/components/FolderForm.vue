<script setup lang="ts">
// 新增或修改掃描資料夾（D45）。名稱與位置建立後不能改；永久移除與進階設定只能改設定檔。
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { HttpError } from '@/api/client'
import Icon from '@/components/Icon.vue'
import Msg from '@/components/Msg.vue'
import { t } from '@/i18n'
import { api, type FolderInfo } from '../api'
import { WEEKDAYS, parseCron, suggestName, toCron } from '../schedule'

const props = defineProps<{ digest: string; used: string[]; canPick: boolean; editing?: FolderInfo | null }>()
const emit = defineEmits<{ saved: [name: string]; cancel: [] }>()

const LEVELS = {
  observe: { rename: false, remove: 'none', text: 'app.folderForm.levelObserve' },
  organize: { rename: true, remove: 'none', text: 'app.folderForm.levelOrganize' },
  full: { rename: true, remove: 'safe', text: 'app.folderForm.levelFull' },
} as const
type Level = keyof typeof LEVELS | 'keep' // keep＝設定檔裡的其他組合（例如永久移除），維持不變

const e = props.editing ?? null
const current = e ? ((Object.keys(LEVELS) as (keyof typeof LEVELS)[]).find((k) => LEVELS[k].rename === e.rename && LEVELS[k].remove === e.remove) ?? 'keep') : 'observe'
const form = reactive({
  name: '',
  root: '',
  schedule: parseCron(e?.cron ?? '0 3 * * *'),
  level: current as Level,
  display: e?.min_display ?? 'clear',
  auto: e?.auto_approve ?? false,
})
const named = ref(false) // 使用者自己改過名稱後，就不再依位置建議
watch(() => form.root, (r) => {
  if (!named.value) form.name = r.trim() ? suggestName(r.trim().replace(/^"|"$/g, ''), props.used) : ''
})

const busy = ref(false)
const error = ref<string | null>(null)
const rename = computed(() => (form.level === 'keep' ? (e?.rename ?? false) : LEVELS[form.level].rename))

// 後端回 428 代表要再確認一次；內容改了就要重新確認
const asking = ref<{ what: 'auto' | 'location'; text: string } | null>(null)
const confirmed = reactive({ auto: false, location: false })
const confirmBox = ref<HTMLElement | null>(null)
watch(() => JSON.stringify(form), () => {
  asking.value = null
  confirmed.auto = confirmed.location = false
})

async function pick(): Promise<void> {
  busy.value = true
  error.value = null
  try {
    const r = await api.post<{ path: string | null }>('/pick-folder')
    if (r.path) form.root = r.path
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
  }
}

async function save(): Promise<void> {
  busy.value = true
  error.value = null
  const perms = form.level === 'keep' ? {} : { rename: LEVELS[form.level].rename, remove: LEVELS[form.level].remove }
  const body = {
    digest: props.digest, cron: toCron(form.schedule), min_display: form.display, ...perms,
    auto_approve: form.auto, confirm_auto_approve: confirmed.auto,
  }
  try {
    if (e) await api.post(`/config/targets/${encodeURIComponent(e.name)}`, undefined, body)
    else await api.post('/config/targets', undefined, { ...body, name: form.name.trim(), root: form.root, confirm_location: confirmed.location })
    emit('saved', e?.name ?? form.name.trim())
  } catch (err) {
    if (err instanceof HttpError && err.status === 428) {
      const auto = form.auto && rename.value && !(e?.auto_approve && e.rename) && !confirmed.auto
      asking.value = { what: auto ? 'auto' : 'location', text: err.message }
      await nextTick()
      confirmBox.value?.focus()
    } else {
      asking.value = null
      error.value = err instanceof Error ? err.message : String(err)
    }
  } finally {
    busy.value = false
  }
}

function confirm(): void {
  if (!asking.value) return
  confirmed[asking.value.what] = true
  void save()
}
</script>

<template>
  <form class="card" @submit.prevent="save">
    <div class="card-head"><h2>{{ e ? t('app.folderForm.editTitle', { name: e.name }) : t('app.folderForm.addTitle') }}</h2></div>
    <div class="card-body stack">
      <div v-if="error" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ error }}</span></div>

      <p v-if="e" class="small"><span class="path">{{ e.root }}</span><br><span class="muted">{{ t('app.folderForm.fixed') }}</span></p>
      <template v-else>
        <div class="field">
          <label for="folder-root">{{ t('app.folderForm.location') }}</label>
          <div class="input-action">
            <input id="folder-root" v-model="form.root" class="input" required autocomplete="off" spellcheck="false" aria-describedby="folder-root-help" />
            <button v-if="canPick" type="button" class="btn btn-secondary" :disabled="busy" @click="pick"><Icon name="folder" :size="16" />{{ t('app.folderForm.browse') }}</button>
          </div>
          <span id="folder-root-help" class="help">{{ t('app.folderForm.locationHelp') }}</span>
        </div>
        <div class="field">
          <label for="folder-name">{{ t('app.folderForm.name') }}</label>
          <input id="folder-name" v-model="form.name" class="input" required maxlength="100" pattern="[A-Za-z0-9_.\-]+" autocomplete="off" aria-describedby="folder-name-help" @input="named = true" />
          <span id="folder-name-help" class="help">{{ t('app.folderForm.nameHelp') }}</span>
        </div>
      </template>

      <fieldset class="stack-sm">
        <legend class="label">{{ t('app.folderForm.autoScan') }}</legend>
        <div class="form-grid">
          <div class="field">
            <label for="folder-kind">{{ t('app.folderForm.frequency') }}</label>
            <select id="folder-kind" v-model="form.schedule.kind" class="select">
              <option value="daily">{{ t('app.folderForm.daily') }}</option>
              <option value="weekly">{{ t('app.folderForm.weekly') }}</option>
              <option value="custom">{{ t('app.folderForm.custom') }}</option>
            </select>
          </div>
          <div v-if="form.schedule.kind === 'weekly'" class="field">
            <label for="folder-day">{{ t('app.folderForm.weekday') }}</label>
            <select id="folder-day" v-model="form.schedule.day" class="select">
              <option v-for="day in WEEKDAYS" :key="day" :value="day">{{ t(`app.weekday.${day}`) }}</option>
            </select>
          </div>
          <div v-if="form.schedule.kind !== 'custom'" class="field">
            <label for="folder-time">{{ t('app.folderForm.time') }}</label>
            <input id="folder-time" v-model="form.schedule.time" type="time" class="input" required />
          </div>
          <div v-else class="field">
            <label for="folder-cron">cron</label>
            <input id="folder-cron" v-model="form.schedule.raw" class="input" required autocomplete="off" spellcheck="false" />
            <span class="help">{{ t('app.folderForm.cronHelp') }}</span>
          </div>
        </div>
        <p class="small muted">{{ t('app.folderForm.scheduleNote') }}</p>
      </fieldset>

      <div class="stack">
        <div class="field">
          <label for="folder-level">{{ t('app.folderForm.level') }}</label>
          <select id="folder-level" v-model="form.level" class="select">
            <option v-if="current === 'keep'" value="keep">{{ t(e?.remove === 'permanent' ? 'app.folderForm.keepPermanent' : 'app.folderForm.keepCustom') }}</option>
            <option v-for="(l, k) in LEVELS" :key="k" :value="k">{{ t(l.text) }}</option>
          </select>
          <span class="help">{{ t('app.folderForm.levelHelp') }}</span>
        </div>
        <div class="field">
          <label for="folder-display">{{ t('app.folderForm.display') }}</label>
          <select id="folder-display" v-model="form.display" class="select">
            <option value="clear">{{ t('app.folderForm.displayClear') }}</option>
            <option value="masked">{{ t('app.folderForm.displayMasked') }}</option>
          </select>
        </div>
      </div>

      <div v-if="current === 'keep' && e?.remove === 'permanent' && form.level !== 'keep'" class="alert alert-warning">
        <Icon name="alert" :size="16" /><span>{{ t('app.folderForm.closePermanent') }}</span>
      </div>

      <div v-if="rename || form.auto" class="stack-sm">
        <label class="check"><input v-model="form.auto" type="checkbox" />{{ t('app.folderForm.auto') }}</label>
        <p class="small muted">{{ t('app.folderForm.autoNote') }}</p>
      </div>

      <p v-if="e?.advanced.length" class="small muted"><Msg k="app.folderForm.advanced" :params="{ list: e.advanced.join(t('app.sep.list')) }" /></p>
    </div>

    <div v-if="asking" ref="confirmBox" class="card-foot stack-sm" role="group" aria-labelledby="folder-confirm" tabindex="-1">
      <div class="alert alert-warning">
        <Icon name="alert" :size="16" />
        <span><strong id="folder-confirm">{{ t(asking.what === 'auto' ? 'app.folderForm.askAuto' : 'app.folderForm.askLocation') }}</strong>{{ t('app.folderForm.askDetail', { text: asking.text }) }}</span>
      </div>
      <div class="form-actions">
        <button type="button" class="btn btn-secondary" :disabled="busy" @click="confirm">{{ t(asking.what === 'auto' ? 'app.folderForm.confirmAuto' : 'app.folderForm.confirmLocation') }}</button>
        <button type="button" class="btn" :disabled="busy" @click="asking = null">{{ t('app.action.backToEdit') }}</button>
      </div>
    </div>
    <div v-else class="card-foot form-actions">
      <button type="button" class="btn btn-ghost" :disabled="busy" @click="emit('cancel')">{{ t('app.action.cancel') }}</button>
      <button type="submit" class="btn" :disabled="busy || (!e && (!form.root.trim() || !form.name.trim()))">{{ t(e ? 'app.save' : 'app.folderForm.add') }}</button>
    </div>
  </form>
</template>
