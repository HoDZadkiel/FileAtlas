<script setup lang="ts">
// 新增或修改掃描資料夾（D45）。名稱與位置建立後不能改；永久移除與進階設定只能改設定檔。
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { HttpError } from '@/api/client'
import Icon from '@/components/Icon.vue'
import { api, type FolderInfo } from '../api'
import { WEEKDAYS, parseCron, suggestName, toCron } from '../schedule'

const props = defineProps<{ digest: string; used: string[]; canPick: boolean; editing?: FolderInfo | null }>()
const emit = defineEmits<{ saved: [name: string]; cancel: [] }>()

const LEVELS = {
  observe: { rename: false, remove: 'none', text: '只能查詢與建議（observe）' },
  organize: { rename: true, remove: 'none', text: '可以整理：搬移、改名、建立資料夾（organize）' },
  full: { rename: true, remove: 'safe', text: '可以整理與移除：移除的檔案可還原（full）' },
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
    <div class="card-head"><h2>{{ e ? `修改 ${e.name}` : '加入資料夾' }}</h2></div>
    <div class="card-body stack">
      <div v-if="error" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ error }}</span></div>

      <p v-if="e" class="small"><span class="path">{{ e.root }}</span><br><span class="muted">名稱與位置不能改。要換位置，請加入新的資料夾，再停用這一個。</span></p>
      <template v-else>
        <div class="field">
          <label for="folder-root">位置</label>
          <div class="input-action">
            <input id="folder-root" v-model="form.root" class="input" required autocomplete="off" spellcheck="false" aria-describedby="folder-root-help" />
            <button v-if="canPick" type="button" class="btn btn-secondary" :disabled="busy" @click="pick"><Icon name="folder" :size="16" />瀏覽</button>
          </div>
          <span id="folder-root-help" class="help">完整路徑。目前是試用版，請先用檔案不多、已有備份的小資料夾。</span>
        </div>
        <div class="field">
          <label for="folder-name">名稱</label>
          <input id="folder-name" v-model="form.name" class="input" required maxlength="100" pattern="[A-Za-z0-9_.\-]+" autocomplete="off" aria-describedby="folder-name-help" @input="named = true" />
          <span id="folder-name-help" class="help">AI 用這個名稱指定資料夾；只能用英文、數字和 . _ -，之後不能改。</span>
        </div>
      </template>

      <fieldset class="stack-sm">
        <legend class="label">自動掃描</legend>
        <div class="form-grid">
          <div class="field">
            <label for="folder-kind">頻率</label>
            <select id="folder-kind" v-model="form.schedule.kind" class="select">
              <option value="daily">每天</option>
              <option value="weekly">每週</option>
              <option value="custom">自訂（cron）</option>
            </select>
          </div>
          <div v-if="form.schedule.kind === 'weekly'" class="field">
            <label for="folder-day">星期</label>
            <select id="folder-day" v-model="form.schedule.day" class="select">
              <option v-for="(text, day) in WEEKDAYS" :key="day" :value="day">{{ text }}</option>
            </select>
          </div>
          <div v-if="form.schedule.kind !== 'custom'" class="field">
            <label for="folder-time">時間</label>
            <input id="folder-time" v-model="form.schedule.time" type="time" class="input" required />
          </div>
          <div v-else class="field">
            <label for="folder-cron">cron</label>
            <input id="folder-cron" v-model="form.schedule.raw" class="input" required autocomplete="off" spellcheck="false" />
            <span class="help">分 時 日 月 星期；星期請用 mon～sun</span>
          </div>
        </div>
        <p class="small muted">只在常駐服務執行時自動掃描；臨時服務要按「立即掃描」。</p>
      </fieldset>

      <div class="stack">
        <div class="field">
          <label for="folder-level">AI 最多能做什麼</label>
          <select id="folder-level" v-model="form.level" class="select">
            <option v-if="current === 'keep'" value="keep">維持設定檔的設定{{ e?.remove === 'permanent' ? '（含永久移除）' : '（自訂）' }}</option>
            <option v-for="(l, k) in LEVELS" :key="k" :value="k">{{ l.text }}</option>
          </select>
          <span class="help">這是上限；每把 API key 還可以設得更嚴。</span>
        </div>
        <div class="field">
          <label for="folder-display">AI 看到的名稱</label>
          <select id="folder-display" v-model="form.display" class="select">
            <option value="clear">真實檔名</option>
            <option value="masked">一律用假名（masked）</option>
          </select>
        </div>
      </div>

      <div v-if="current === 'keep' && e?.remove === 'permanent' && form.level !== 'keep'" class="alert alert-warning">
        <Icon name="alert" :size="16" /><span>儲存後會關閉永久移除；要再開啟只能改設定檔。</span>
      </div>

      <div v-if="rename || form.auto" class="stack-sm">
        <label class="check"><input v-model="form.auto" type="checkbox" />搬移與改名自動核准</label>
        <p class="small muted">預設要由你在命令列逐份核准。移除檔案不受這個選項影響，一定要核准。</p>
      </div>

      <p v-if="e?.advanced.length" class="small muted">另有進階設定，儲存時會原樣保留：<code>{{ e.advanced.join('、') }}</code></p>
    </div>

    <div v-if="asking" ref="confirmBox" class="card-foot stack-sm" role="group" aria-labelledby="folder-confirm" tabindex="-1">
      <div class="alert alert-warning">
        <Icon name="alert" :size="16" />
        <span><strong id="folder-confirm">{{ asking.what === 'auto' ? '確定要自動核准搬移與改名？' : '確定要掃描這個位置？' }}</strong>{{ asking.text }}。</span>
      </div>
      <div class="form-actions">
        <button type="button" class="btn btn-secondary" :disabled="busy" @click="confirm">{{ asking.what === 'auto' ? '確定自動核准' : '確定使用這個位置' }}</button>
        <button type="button" class="btn" :disabled="busy" @click="asking = null">返回修改</button>
      </div>
    </div>
    <div v-else class="card-foot form-actions">
      <button type="button" class="btn btn-ghost" :disabled="busy" @click="emit('cancel')">取消</button>
      <button type="submit" class="btn" :disabled="busy || (!e && (!form.root.trim() || !form.name.trim()))">{{ e ? '儲存' : '加入' }}</button>
    </div>
  </form>
</template>
