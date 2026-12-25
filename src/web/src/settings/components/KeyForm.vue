<script setup lang="ts">
// 建立或修改 API key（D38 權限、D39 白名單）。建立後 key 能存取哪些 target、可否觸發掃描就不能再改
// （與 CLI `apikey edit` 相同），要改請撤銷後重建。
import { computed, nextTick, reactive, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import Msg from '@/components/Msg.vue'
import { t } from '@/i18n'
import { REMOVE_LEVEL } from '@/utils/labels'
import { api, type ApiKeyInfo, type Scope, type TargetInfo } from '../api'
import ScopeNode from './ScopeNode.vue'

const props = defineProps<{ targets: TargetInfo[]; editing?: ApiKeyInfo | null }>()
const emit = defineEmits<{ saved: [key: ApiKeyInfo, plaintext: string | null]; cancel: [] }>()

const PRESETS = {
  observe: { rename: false, remove: 'none' },
  organize: { rename: true, remove: 'none' },
  full: { rename: true, remove: 'safe' },
} as const

const e = props.editing ?? null
const form = reactive({
  name: '',
  allTargets: e ? e.targets === null : false, // 範圍要使用者自己選，不預設成全部
  targets: e?.targets ? [...e.targets] : ([] as string[]),
  rename: e ? e.rename : false,
  remove: e ? e.remove : 'none',
  display: e ? e.display : 'clear',
  canScan: e ? e.can_trigger_scan : false,
  scope: structuredClone(e?.scope ?? {}) as Scope,
})
const busy = ref(false)
const error = ref<string | null>(null)

const visibleTargets = computed(() => (form.allTargets ? props.targets : props.targets.filter((x) => form.targets.includes(x.name))))

const preset = computed(() => (Object.keys(PRESETS) as (keyof typeof PRESETS)[]).find((k) => PRESETS[k].rename === form.rename && PRESETS[k].remove === form.remove))

function applyPreset(name: keyof typeof PRESETS): void {
  form.rename = PRESETS[name].rename
  form.remove = PRESETS[name].remove
}

/** 勾選一個資料夾：取代它底下已勾選的資料夾；取消勾選就移除。空清單＝整個 target。 */
function toggle(target: string, path: string): void {
  const cur = form.scope[target] ?? []
  const next = cur.includes(path) ? cur.filter((p) => p !== path) : [...cur.filter((p) => !p.startsWith(path + '/')), path]
  if (next.length) form.scope[target] = next
  else delete form.scope[target]
}

function limited(target: TargetInfo): string[] {
  const out: string[] = []
  if (form.rename && !target.max_rename) out.push(t('app.keyForm.noRename'))
  const order = ['none', 'safe', 'permanent']
  if (order.indexOf(form.remove) > order.indexOf(target.max_remove)) out.push(target.max_remove === 'none' ? t('app.keyForm.noRemove') : t('app.keyForm.removeUpTo', { level: REMOVE_LEVEL[target.max_remove]?.text ?? target.max_remove }))
  if (form.display === 'clear' && target.min_display === 'masked') out.push(t('app.keyForm.maskedOnly'))
  return out
}

// 永久移除多一道確認（D42），避免在選單誤選：第一次送出只顯示確認區塊，後端也會檢查 confirm_permanent
const confirming = ref(false)
const confirmBox = ref<HTMLElement | null>(null)
const needsConfirm = computed(() => form.remove === 'permanent' && e?.remove !== 'permanent')
watch(() => JSON.stringify(form), () => (confirming.value = false)) // 內容改了就要重新確認

function useSafe(): void {
  form.remove = 'safe'
}

async function submit(): Promise<void> {
  if (needsConfirm.value) { // 在欄位按 Enter 也只會走到這裡；真正儲存要按確認區塊的按鈕
    confirming.value = true
    await nextTick()
    confirmBox.value?.focus()
    return
  }
  await save()
}

async function save(): Promise<void> {
  busy.value = true
  error.value = null
  const scope = Object.fromEntries(Object.entries(form.scope).filter(([name]) => visibleTargets.value.some((x) => x.name === name)))
  try {
    if (e) {
      const r = await api.post<{ key: ApiKeyInfo }>(`/keys/${encodeURIComponent(e.name)}`, undefined, {
        rename: form.rename, remove: form.remove, display: form.display, scope, confirm_permanent: confirming.value,
      })
      emit('saved', r.key, null)
    } else {
      const r = await api.post<{ key: ApiKeyInfo; plaintext: string }>('/keys', undefined, {
        name: form.name.trim(), targets: form.allTargets ? null : form.targets, preset: 'observe',
        rename: form.rename, remove: form.remove, display: form.display, can_trigger_scan: form.canScan,
        scope: Object.keys(scope).length ? scope : null, confirm_permanent: confirming.value,
      })
      emit('saved', r.key, r.plaintext)
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <form class="card" @submit.prevent="submit">
    <div class="card-head"><h2>{{ e ? t('app.keyForm.editTitle', { name: e.name }) : t('app.keyForm.createTitle') }}</h2></div>
    <div class="card-body stack">
      <div v-if="error" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ error }}</span></div>

      <div class="form-grid">
        <div v-if="!e" class="field">
          <label for="key-name">{{ t('app.keyForm.name') }}</label>
          <input id="key-name" v-model="form.name" class="input" required maxlength="100" autocomplete="off" />
          <span class="help">{{ t('app.keyForm.nameHelp') }}</span>
        </div>
        <div class="field">
          <label for="key-display">{{ t('app.keyForm.display') }}</label>
          <select id="key-display" v-model="form.display" class="select">
            <option value="clear">{{ t('app.keyForm.displayClear') }}</option>
            <option value="masked">{{ t('app.keyForm.displayMasked') }}</option>
          </select>
        </div>
      </div>

      <fieldset v-if="!e" class="stack-sm">
        <legend class="label">{{ t('app.keyForm.targets') }}</legend>
        <label class="check"><input v-model="form.allTargets" type="checkbox" />{{ t('app.keyForm.allTargets') }}</label>
        <template v-if="!form.allTargets">
          <label v-for="x in targets" :key="x.name" class="check"><input v-model="form.targets" type="checkbox" :value="x.name" />{{ x.name }}</label>
        </template>
        <p v-if="!form.allTargets && !form.targets.length" class="small muted">{{ t('app.keyForm.pickTarget') }}</p>
      </fieldset>

      <fieldset class="stack-sm">
        <legend class="label">{{ t('app.keyForm.perms') }}</legend>
        <div class="row">
          <span class="small muted">{{ t('app.keyForm.quickLabel') }}</span>
          <div class="segmented" role="group" :aria-label="t('app.keyForm.quickAria')">
            <button v-for="(_, name) in PRESETS" :key="name" type="button" :aria-pressed="preset === name" @click="applyPreset(name)">{{ name }}</button>
          </div>
        </div>
        <label class="check"><input v-model="form.rename" type="checkbox" />{{ t('app.keyForm.rename') }}</label>
        <div class="field">
          <label for="key-remove">{{ t('app.keyForm.remove') }}</label>
          <select id="key-remove" v-model="form.remove" class="select">
            <option value="none">{{ t('app.keyForm.removeNone') }}</option>
            <option value="safe">{{ t('app.keyForm.removeSafe') }}</option>
            <option value="permanent">{{ t('app.keyForm.removePermanent') }}</option>
          </select>
        </div>
        <label v-if="!e" class="check"><input v-model="form.canScan" type="checkbox" />{{ t('app.keyForm.canScan') }}</label>
        <div v-for="x in visibleTargets.filter((v) => limited(v).length)" :key="x.name" class="alert alert-warning">
          <Icon name="alert" :size="16" />
          <span><Msg k="app.keyForm.limited" :params="{ target: x.name, limits: limited(x).join(t('app.sep.list')) }" /></span>
        </div>
        <p v-if="!form.rename && form.remove === 'none'" class="small muted">{{ t('app.keyForm.suggestOnly') }}</p>
        <div v-if="form.remove === 'permanent'" class="alert alert-danger">
          <Icon name="alert" :size="16" />
          <span><Msg k="app.keyForm.permanentNote" :params="{ command: `DELETE <${t('app.keyForm.amount')}>` }" /></span>
        </div>
      </fieldset>

      <fieldset class="stack-sm">
        <legend class="label">{{ t('app.keyForm.scope') }}</legend>
        <p class="small muted">{{ t('app.keyForm.scopeHelp') }}</p>
        <div v-for="x in visibleTargets" :key="x.name" class="stack-sm">
          <div class="row">
            <strong>{{ x.name }}</strong>
            <span class="xs muted">{{ form.scope[x.name]?.length ? t('app.keyForm.scopeDirs', { count: form.scope[x.name]?.length }) : t('app.keyForm.scopeAll') }}</span>
          </div>
          <div class="scope-box">
            <ScopeNode :target="x.name" path="" :selected="form.scope[x.name] ?? []" :covered="false" @toggle="(p: string) => toggle(x.name, p)" />
          </div>
        </div>
      </fieldset>
    </div>
    <div v-if="confirming" ref="confirmBox" class="card-foot stack-sm" role="group" aria-labelledby="confirm-permanent" tabindex="-1">
      <div class="alert alert-danger">
        <Icon name="alert" :size="16" />
        <span><strong id="confirm-permanent">{{ t('app.keyForm.askPermanent', { name: e ? e.name : form.name.trim() }) }}</strong>{{ t('app.keyForm.permanentRisk') }}</span>
      </div>
      <div class="form-actions">
        <button type="button" class="btn btn-ghost" :disabled="busy" @click="confirming = false">{{ t('app.action.backToEdit') }}</button>
        <button type="button" class="btn btn-secondary" :disabled="busy" @click="save">{{ t('app.keyForm.confirmPermanent') }}</button>
        <button type="button" class="btn" :disabled="busy" @click="useSafe">{{ t('app.keyForm.useSafe') }}</button>
      </div>
    </div>
    <div v-else class="card-foot form-actions">
      <button type="button" class="btn btn-ghost" :disabled="busy" @click="emit('cancel')">{{ t('app.action.cancel') }}</button>
      <button type="submit" class="btn" :disabled="busy || (!e && !form.name.trim()) || (!form.allTargets && !form.targets.length)">{{ t(e ? 'app.save' : 'app.keyForm.create') }}</button>
    </div>
  </form>
</template>
