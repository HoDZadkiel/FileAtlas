<script setup lang="ts">
// agent 紀錄（D40）：audit_log 的篩選與匯出 CSV。匯出是同源下載，不經任何外部服務。
import { computed, reactive, ref } from 'vue'
import DataTable, { type Column } from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import Pager from '@/components/Pager.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useCursorList, useLoader } from '@/composables/useLoader'
import { t } from '@/i18n'
import { dateInputToIso, formatTime } from '@/utils/format'
import { AUDIT_INTERFACE, AUDIT_STATUS, auditTool, label } from '@/utils/labels'
import { visible } from '@/utils/visible'
import { api, buildUrl, type AuditItem } from '../api'

const EMPTY = { since: '', until: '', key: '', tool: '', status: '', interface: 'agent' } // 預設只看 agent 的呼叫（REST 與 MCP）
const draft = reactive({ ...EMPTY })
const applied = ref({ ...EMPTY })
// 日期是使用者當地的日期；後端把沒有時區的時間當成 UTC
const query = computed(() => ({
  ...applied.value,
  since: dateInputToIso(applied.value.since),
  until: dateInputToIso(applied.value.until),
}))
const fetchPage = (cursor: string | null) =>
  api.get<{ items: AuditItem[]; next_cursor: string | null }>('/audit', { ...query.value, limit: 50, cursor })
const list = useCursorList<AuditItem>(fetchPage)
const { data, error, loading, reload } = useLoader(applied, async () => {
  const res = await fetchPage(null)
  list.reset(res)
  return res
})
const csvError = ref('')

/** 下載不能帶標頭，所以先拿一次性的 ticket。 */
async function exportCsv(): Promise<void> {
  csvError.value = ''
  try {
    const { ticket } = await api.post<{ ticket: string }>('/audit/ticket')
    const link = document.createElement('a')
    link.href = buildUrl('/audit.csv', { ...query.value, ticket })
    link.download = 'fileatlas-audit.csv'
    link.click()
  } catch (e) {
    csvError.value = (e as Error).message
  }
}

// 網頁帳號與本機操作沒有 API key，才需要「操作者」欄；預設只看 agent 的呼叫，不顯示
const columns = computed<Column[]>(() => [
  { key: 'ts', label: t('app.audit.time'), class: 'nowrap' },
  { key: 'interface', label: t('app.audit.source') },
  { key: 'api_key', label: 'API key', primary: true, class: 'nowrap' },
  ...(applied.value.interface === 'agent' ? [] : [{ key: 'caller', label: t('app.audit.caller'), class: 'nowrap' }]),
  { key: 'tool', label: t('app.audit.action') },
  { key: 'status', label: t('app.audit.result') },
  { key: 'detail', label: t('app.audit.detail'), hideMobile: true },
])
const AGENT = ['rest', 'mcp-stdio', 'mcp-http']

/** 動作、操作者、參數與錯誤訊息都可能含有 agent 或登入者送來的文字，不能換行或改變方向來冒充紀錄。 */
const shown = (text: string): string => visible(text, true)

function detail(r: AuditItem): string {
  const parts: string[] = []
  if (r.params?.plan_id) parts.push(t('app.audit.plan', { id: shown(String(r.params.plan_id)) }))
  if (r.result_count !== null) parts.push(t('app.audit.count', { count: r.result_count }))
  if (r.error) parts.push(shown(r.error))
  return parts.join(t('app.sep.detail')) || '—'
}

function apply(): void {
  applied.value = { ...draft }
}

function clear(): void {
  Object.assign(draft, EMPTY)
  apply()
}
</script>

<template>
  <div class="page-head">
    <div>
      <h1>{{ t('app.nav.audit') }}</h1>
      <p class="sub">{{ t('app.audit.intro') }}</p>
    </div>
    <div class="page-head-actions">
      <button type="button" class="btn btn-secondary btn-sm" @click="exportCsv"><Icon name="file" :size="14" />{{ t('app.audit.exportCsv') }}</button>
    </div>
  </div>
  <div v-if="csvError" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ csvError }}</span></div>

  <form class="card" role="search" @submit.prevent="apply">
    <div class="card-body stack-sm">
      <div class="form-grid">
        <div class="field"><label for="a-since">{{ t('app.audit.since') }}</label><input id="a-since" v-model="draft.since" class="input" type="date" /></div>
        <div class="field"><label for="a-until">{{ t('app.audit.until') }}</label><input id="a-until" v-model="draft.until" class="input" type="date" /></div>
        <div class="field"><label for="a-key">{{ t('app.audit.keyName') }}</label><input id="a-key" v-model="draft.key" class="input" autocomplete="off" /></div>
        <div class="field"><label for="a-tool">{{ t('app.audit.toolPrefix') }}</label><input id="a-tool" v-model="draft.tool" class="input" :placeholder="t('app.audit.toolExample')" autocomplete="off" /></div>
        <div class="field">
          <label for="a-status">{{ t('app.audit.result') }}</label>
          <select id="a-status" v-model="draft.status" class="select">
            <option value="">{{ t('app.audit.all') }}</option>
            <option v-for="(l, k) in AUDIT_STATUS" :key="k" :value="k">{{ l.text }}</option>
          </select>
        </div>
        <div class="field">
          <label for="a-if">{{ t('app.audit.source') }}</label>
          <select id="a-if" v-model="draft.interface" class="select">
            <option value="agent">{{ t('app.audit.agentOnly') }}</option>
            <option value="">{{ t('app.audit.all') }}</option>
            <option v-for="(l, k) in AUDIT_INTERFACE" :key="k" :value="k">{{ l.text }}</option>
          </select>
        </div>
      </div>
      <div class="form-actions">
        <button type="button" class="btn btn-ghost btn-sm" @click="clear">{{ t('app.audit.clear') }}</button>
        <button type="submit" class="btn btn-sm"><Icon name="search" :size="14" />{{ t('app.audit.filter') }}</button>
      </div>
    </div>
  </form>

  <LoadingBlock v-if="loading && !data" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <section v-else-if="data" class="card">
    <EmptyState v-if="!list.items.value.length" icon="history" :title="t('app.audit.emptyTitle')" :text="t(applied.interface === 'agent' ? 'app.audit.emptyAgent' : 'app.audit.emptyOther')" />
    <DataTable v-else :columns="columns" :rows="list.items.value" :row-key="(r) => r.id" :caption="t('app.nav.audit')">
      <template #cell-ts="{ row }"><span class="path">{{ formatTime(row.ts) }}</span></template>
      <template #cell-interface="{ row }"><StatusChip :label="label(AUDIT_INTERFACE, row.interface)" /></template>
      <template #cell-api_key="{ row }"><span class="nowrap">{{ row.api_key ? shown(row.api_key) : (AGENT.includes(row.interface) ? t('app.audit.unknownKey') : '—') }}</span></template>
      <template #cell-caller="{ row }"><span class="nowrap">{{ row.api_key ? '—' : shown(row.caller ?? '—') }}</span></template>
      <template #cell-tool="{ row }">{{ shown(auditTool(row.tool)) }}<div v-if="auditTool(row.tool) !== row.tool" class="mono xs muted">{{ shown(row.tool) }}</div></template>
      <template #cell-status="{ row }"><StatusChip :label="label(AUDIT_STATUS, row.status)" /></template>
      <template #cell-detail="{ row }"><span class="small prewrap">{{ detail(row) }}</span></template>
    </DataTable>
  </section>
  <p v-if="list.moreError.value" class="alert alert-danger" role="alert">{{ list.moreError.value }}</p>
  <Pager v-if="!loading && !error" :loading="list.loadingMore.value" :has-more="!!list.cursor.value" @more="list.more" />
</template>
