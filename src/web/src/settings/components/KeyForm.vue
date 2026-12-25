<script setup lang="ts">
// 建立或修改 API key（D38 權限、D39 白名單）。建立後 key 能存取哪些 target、可否觸發掃描就不能再改
// （與 CLI `apikey edit` 相同），要改請撤銷後重建。
import { computed, nextTick, reactive, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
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

const visibleTargets = computed(() => (form.allTargets ? props.targets : props.targets.filter((t) => form.targets.includes(t.name))))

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

function limited(t: TargetInfo): string[] {
  const out: string[] = []
  if (form.rename && !t.max_rename) out.push('不能改名搬移')
  const order = ['none', 'safe', 'permanent']
  if (order.indexOf(form.remove) > order.indexOf(t.max_remove)) out.push(t.max_remove === 'none' ? '不能移除' : `移除最多到「${REMOVE_LEVEL[t.max_remove]?.text ?? t.max_remove}」`)
  if (form.display === 'clear' && t.min_display === 'masked') out.push('只能看到假名')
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
  const scope = Object.fromEntries(Object.entries(form.scope).filter(([t]) => visibleTargets.value.some((x) => x.name === t)))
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
    <div class="card-head"><h2>{{ e ? `修改 ${e.name}` : '建立 API key' }}</h2></div>
    <div class="card-body stack">
      <div v-if="error" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ error }}</span></div>

      <div class="form-grid">
        <div v-if="!e" class="field">
          <label for="key-name">名稱</label>
          <input id="key-name" v-model="form.name" class="input" required maxlength="100" autocomplete="off" />
          <span class="help">例如 claude-desktop；之後用來辨識紀錄</span>
        </div>
        <div class="field">
          <label for="key-display">顯示</label>
          <select id="key-display" v-model="form.display" class="select">
            <option value="clear">真實檔名</option>
            <option value="masked">masked（假名）</option>
          </select>
        </div>
      </div>

      <fieldset v-if="!e" class="stack-sm">
        <legend class="label">可存取的 target</legend>
        <label class="check"><input v-model="form.allTargets" type="checkbox" />全部（含之後新增的）</label>
        <template v-if="!form.allTargets">
          <label v-for="t in targets" :key="t.name" class="check"><input v-model="form.targets" type="checkbox" :value="t.name" />{{ t.name }}</label>
        </template>
        <p v-if="!form.allTargets && !form.targets.length" class="small muted">請至少選一個 target，或勾選「全部」。</p>
      </fieldset>

      <fieldset class="stack-sm">
        <legend class="label">權限</legend>
        <div class="row">
          <span class="small muted">快速套用：</span>
          <div class="segmented" role="group" aria-label="快速套用權限">
            <button v-for="(_, name) in PRESETS" :key="name" type="button" :aria-pressed="preset === name" @click="applyPreset(name)">{{ name }}</button>
          </div>
        </div>
        <label class="check"><input v-model="form.rename" type="checkbox" />改名、搬移、建立資料夾（rename）</label>
        <div class="field">
          <label for="key-remove">移除（remove）</label>
          <select id="key-remove" v-model="form.remove" class="select">
            <option value="none">不可移除</option>
            <option value="safe">安全移除：移入 .fileatlasdelete，可還原</option>
            <option value="permanent">永久移除：真正刪除，無法復原</option>
          </select>
        </div>
        <label v-if="!e" class="check"><input v-model="form.canScan" type="checkbox" />可以觸發掃描</label>
        <div v-for="t in visibleTargets.filter((x) => limited(x).length)" :key="t.name" class="alert alert-warning">
          <Icon name="alert" :size="16" />
          <span><strong>{{ t.name }}</strong> 的資料夾上限較低，這把 key 在這裡：{{ limited(t).join('、') }}。要放寬，請到「資料夾」修改 {{ t.name }} 的權限；不用重建 key。</span>
        </div>
        <p v-if="!form.rename && form.remove === 'none'" class="small muted">兩者都關閉時，agent 只能提出建議，由你匯出腳本自行執行。</p>
        <div v-if="form.remove === 'permanent'" class="alert alert-danger">
          <Icon name="alert" :size="16" />
          <span>永久移除還需要 target 設定 <code>max_remove: permanent</code> 與 <code>allow_permanent_remove: true</code>；每份含永久移除的 Plan 都要你在 CLI 輸入 <code>DELETE &lt;數量&gt;</code> 才會執行。</span>
        </div>
      </fieldset>

      <fieldset class="stack-sm">
        <legend class="label">目錄白名單</legend>
        <p class="small muted">不勾任何資料夾＝整個 target。勾選後，這把 key 只看得到勾選的資料夾（含底下全部），其他項目對它不存在。</p>
        <div v-for="t in visibleTargets" :key="t.name" class="stack-sm">
          <div class="row">
            <strong>{{ t.name }}</strong>
            <span class="xs muted">{{ (form.scope[t.name]?.length ?? 0) ? `${form.scope[t.name]?.length} 個資料夾` : '整個 target' }}</span>
          </div>
          <div class="scope-box">
            <ScopeNode :target="t.name" path="" :selected="form.scope[t.name] ?? []" :covered="false" @toggle="(p: string) => toggle(t.name, p)" />
          </div>
        </div>
      </fieldset>
    </div>
    <div v-if="confirming" ref="confirmBox" class="card-foot stack-sm" role="group" aria-labelledby="confirm-permanent" tabindex="-1">
      <div class="alert alert-danger">
        <Icon name="alert" :size="16" />
        <span><strong id="confirm-permanent">確定要讓「{{ e ? e.name : form.name.trim() }}」可以提出永久刪除？</strong>永久刪除不經過隔離區，核准執行後無法復原。只是要整理檔案的話，安全移除就夠了，而且可以還原。</span>
      </div>
      <div class="form-actions">
        <button type="button" class="btn btn-ghost" :disabled="busy" @click="confirming = false">返回修改</button>
        <button type="button" class="btn btn-secondary" :disabled="busy" @click="save">確定允許永久刪除</button>
        <button type="button" class="btn" :disabled="busy" @click="useSafe">改用安全移除</button>
      </div>
    </div>
    <div v-else class="card-foot form-actions">
      <button type="button" class="btn btn-ghost" :disabled="busy" @click="emit('cancel')">取消</button>
      <button type="submit" class="btn" :disabled="busy || (!e && !form.name.trim()) || (!form.allTargets && !form.targets.length)">{{ e ? '儲存' : '建立' }}</button>
    </div>
  </form>
</template>
