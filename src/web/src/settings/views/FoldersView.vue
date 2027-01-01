<script setup lang="ts">
// 掃描資料夾（D45）：新增、修改、停用、立即掃描。寫入的是使用者的 YAML 設定檔，服務會自動套用。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import DataTable, { type Column } from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import Msg from '@/components/Msg.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import { t } from '@/i18n'
import { formatTime } from '@/utils/format'
import { DISPLAY_MODE, FOLDER_LEVEL, FOLDER_STATE, REMOVE_LEVEL, SCAN_STATUS, label } from '@/utils/labels'
import { visible } from '@/utils/visible'
import { api, type FolderInfo, type FolderList, type ServiceStatus } from '../api'
import { away } from '../away'
import FolderForm from '../components/FolderForm.vue'
import { describeCron } from '../schedule'

const tick = ref(0)
const { data, error, loading, reload } = useLoader(tick, () => api.get<FolderList>('/config/targets'))
const mode = ref<'list' | 'create' | 'edit'>('list')
const editing = ref<FolderInfo | null>(null)
const actionError = ref<string | null>(null)
const notice = ref<string | null>(null)
const busy = ref(false)
watch(away, (hidden) => { // 視窗關掉再開：上一次的結果已經過時，服務狀態也可能變了
  notice.value = null
  if (!hidden) void checkService()
})

const columns = computed<Column[]>(() => [
  { key: 'name', label: t('app.folders.folder'), primary: true },
  { key: 'scan', label: t('app.folders.lastScan') },
  { key: 'schedule', label: t('app.folders.autoScan') },
  { key: 'perms', label: t('app.folders.perms') },
  { key: 'actions', label: t('app.folders.actions'), class: 'nowrap' },
])
const PENDING = ['queued', 'running']
const isPending = (f: FolderInfo): boolean => !!f.scan && PENDING.includes(f.scan.status)
const level = (f: FolderInfo): string => {
  if (f.remove === 'none') return f.rename ? 'organize' : 'observe'
  return f.rename && f.remove === 'safe' ? 'full' : 'custom'
}

// 服務有沒有在執行：查詢較慢，另外載入，不擋清單
const serving = ref<boolean | null>(null)
async function checkService(): Promise<void> {
  try {
    serving.value = (await api.get<ServiceStatus>('/status')).responding
  } catch {
    serving.value = null // 不知道就不顯示提示
  }
}
void checkService()

// 提示顯示期間服務可能已經啟動（例如升級後視窗比服務早開啟），和「服務」頁一樣定期再查
const refresher = setInterval(() => {
  if (!serving.value && mode.value === 'list' && !document.hidden && !away.value) void checkService()
}, 10_000)

// 有掃描在等待或執行時定期更新；服務沒執行時不會有變化，不用查
let left = false
onBeforeUnmount(() => {
  left = true
  clearInterval(refresher)
})
const watching = computed(() => (data.value?.items ?? []).some(isPending))
async function poll(): Promise<void> {
  while (!left) {
    await new Promise((r) => setTimeout(r, 2000))
    if (left || mode.value !== 'list' || !watching.value || away.value) continue
    try {
      if (serving.value === false) await checkService()
      else data.value = await api.get<FolderList>('/config/targets')
    } catch {
      // 單次失敗不打斷，下一輪再試
    }
  }
}
void poll()

async function run(action: () => Promise<unknown>, done: string | null): Promise<void> {
  busy.value = true
  actionError.value = notice.value = null
  try {
    await action()
    notice.value = done
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
    tick.value += 1
  }
}

const scan = (f: FolderInfo): Promise<void> => run(async () => {
  await api.post(`/config/targets/${encodeURIComponent(f.name)}/scan`)
  void checkService()
}, null)
const toggle = (f: FolderInfo): Promise<void> => run(
  () => api.post(`/config/targets/${encodeURIComponent(f.name)}`, undefined, { digest: data.value?.digest, enabled: !f.enabled }),
  t(f.enabled ? 'app.folders.disabled' : 'app.folders.enabled', { name: f.name }),
)
const openConfig = (): Promise<void> => run(() => api.post('/open-config'), null)

function open(which: 'create' | 'edit', f: FolderInfo | null = null): void {
  editing.value = f
  mode.value = which
  actionError.value = notice.value = null
}

function saved(name: string): void {
  notice.value = t(mode.value === 'create' ? 'app.folders.added' : 'app.folders.saved', { name })
  mode.value = 'list'
  tick.value += 1
}

function back(): void { // 設定檔可能在填寫期間被改過，回清單時重新載入
  mode.value = 'list'
  tick.value += 1
}
</script>

<template>
  <div class="page-head">
    <div>
      <h1>{{ t('app.nav.folders') }}</h1>
      <p class="sub">{{ t('app.folders.intro') }}</p>
    </div>
    <div v-if="mode === 'list'" class="page-head-actions">
      <button type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="openConfig">{{ t('app.folders.openConfig') }}</button>
      <button type="button" class="btn" :disabled="!data?.editable" @click="open('create')">{{ t('app.folders.add') }}</button>
    </div>
  </div>

  <LoadingBlock v-if="loading && !data" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <template v-else-if="data">
    <FolderForm v-if="mode !== 'list'" :key="editing?.name ?? ''" :digest="data.digest" :used="data.items.map((f) => f.name)" :can-pick="data.can_pick" :builtin-sensitive="editing?.sensitive_builtin ?? data.sensitive_builtin" :editing="editing" @saved="saved" @cancel="back" />
    <template v-else>
      <div v-if="data.reason" class="alert alert-warning" role="alert"><Icon name="alert" :size="16" /><span>{{ data.reason }}<br>{{ t('app.settings.configFile') }}<code>{{ data.config }}</code></span></div>
      <div v-if="data.unknown" class="alert alert-warning" role="alert"><Icon name="alert" :size="16" /><span>{{ data.unknown }}<br>{{ t('app.settings.configFile') }}<code>{{ data.config }}</code></span></div>
      <div v-if="actionError" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ actionError }}</span></div>
      <div v-else-if="notice" class="alert alert-info" role="status"><Icon name="check" :size="16" /><span>{{ notice }}</span></div>
      <div v-if="serving === false && data.items.length" class="alert alert-neutral">
        <Icon name="info" :size="16" /><span><Msg k="app.folders.notServing"><template #service="{ text }"><RouterLink :to="{ name: 'service' }">{{ text }}</RouterLink></template></Msg></span>
      </div>

      <section class="card">
        <EmptyState v-if="!data.items.length" icon="folder" :title="t('app.folders.emptyTitle')" :text="t('app.folders.emptyText')">
          <RouterLink :to="{ name: 'guide' }">{{ t('app.folders.firstTime') }}</RouterLink>
        </EmptyState>
        <DataTable v-else :columns="columns" :rows="data.items" :row-key="(f) => f.name" :caption="t('app.folders.caption')">
          <template #cell-name="{ row }">
            <div class="row"><strong>{{ row.name }}</strong><StatusChip v-if="!row.enabled" :label="label(FOLDER_STATE, 'disabled')" /></div>
            <div class="path muted">{{ row.root }}</div>
          </template>
          <template #cell-scan="{ row }">
            <StatusChip :label="row.scan ? label(SCAN_STATUS, row.scan.status) : label(FOLDER_STATE, 'never')" />
            <div v-if="row.scan?.finished_at" class="xs muted">{{ formatTime(row.scan.finished_at) }}<template v-if="row.files !== null">・{{ t('common.files', { count: row.files }) }}</template></div>
            <div v-if="row.scan?.notes && ['failed', 'suspicious', 'skipped'].includes(row.scan.status)" class="xs muted">{{ visible(row.scan.notes.replace(/^\w+: /, ''), true) }}</div>
          </template>
          <template #cell-schedule="{ row }"><span class="small">{{ describeCron(row.cron) }}</span><div v-if="row.full_cron" class="xs muted">{{ t('app.folders.fullScan', { schedule: describeCron(row.full_cron) }) }}</div></template>
          <template #cell-perms="{ row }">
            <div class="row">
              <StatusChip :label="label(FOLDER_LEVEL, level(row))" />
              <StatusChip v-if="level(row) === 'custom'" :label="label(REMOVE_LEVEL, row.remove)" />
              <StatusChip v-if="row.auto_approve && row.rename" :label="label(FOLDER_STATE, 'auto')" />
              <StatusChip v-if="row.min_display === 'masked'" :label="label(DISPLAY_MODE, 'masked')" />
            </div>
          </template>
          <template #cell-actions="{ row }">
            <div class="row">
              <button v-if="row.enabled" type="button" class="btn btn-secondary btn-sm" :disabled="busy || isPending(row) || !row.synced" @click="scan(row)">{{ t('app.folders.scanNow') }}</button>
              <button type="button" class="btn btn-ghost btn-sm" :disabled="busy || !data.editable" @click="open('edit', row)">{{ t('app.action.edit') }}</button>
              <button type="button" class="btn btn-ghost btn-sm" :disabled="busy || !data.editable" @click="toggle(row)">{{ t(row.enabled ? 'app.action.disable' : 'app.action.enable') }}</button>
            </div>
          </template>
        </DataTable>
      </section>
    </template>
  </template>
</template>
