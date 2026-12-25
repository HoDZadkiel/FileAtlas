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
import { formatTime } from '@/utils/format'
import { AUDIT_INTERFACE, AUDIT_STATUS, auditTool, label } from '@/utils/labels'
import { api, buildUrl, type AuditItem } from '../api'

const EMPTY = { since: '', until: '', key: '', tool: '', status: '', interface: 'agent' } // 預設只看 agent 的呼叫（REST 與 MCP）
const draft = reactive({ ...EMPTY })
const applied = ref({ ...EMPTY })
const fetchPage = (cursor: string | null) =>
  api.get<{ items: AuditItem[]; next_cursor: string | null }>('/audit', { ...applied.value, limit: 50, cursor })
const list = useCursorList<AuditItem>(fetchPage)
const { data, error, loading, reload } = useLoader(applied, async () => {
  const res = await fetchPage(null)
  list.reset(res)
  return res
})
const csvHref = computed(() => buildUrl('/audit.csv', applied.value))

// 網頁帳號與本機操作沒有 API key，才需要「操作者」欄；預設只看 agent 的呼叫，不顯示
const columns = computed<Column[]>(() => [
  { key: 'ts', label: '時間', class: 'nowrap' },
  { key: 'interface', label: '來源' },
  { key: 'api_key', label: 'API key', primary: true, class: 'nowrap' },
  ...(applied.value.interface === 'agent' ? [] : [{ key: 'caller', label: '操作者', class: 'nowrap' }]),
  { key: 'tool', label: '動作' },
  { key: 'status', label: '結果' },
  { key: 'detail', label: '說明', hideMobile: true },
])
const AGENT = ['rest', 'mcp-stdio', 'mcp-http']

function detail(r: AuditItem): string {
  const parts: string[] = []
  if (r.result_count !== null) parts.push(`${r.result_count} 筆`)
  if (r.error) parts.push(r.error)
  return parts.join('｜') || '—'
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
      <h1>agent 紀錄</h1>
      <p class="sub">每次 REST／MCP 呼叫（含驗證失敗）、CLI 與設定 App 的操作、Executor 的每一步。新的在前；預設只列出 agent 的呼叫（REST 與 MCP）。</p>
    </div>
    <div class="page-head-actions">
      <a class="btn btn-secondary btn-sm" :href="csvHref" download="fileatlas-audit.csv"><Icon name="file" :size="14" />匯出 CSV</a>
    </div>
  </div>

  <form class="card" role="search" @submit.prevent="apply">
    <div class="card-body stack-sm">
      <div class="form-grid">
        <div class="field"><label for="a-since">起始（含）</label><input id="a-since" v-model="draft.since" class="input" type="date" /></div>
        <div class="field"><label for="a-until">結束（不含）</label><input id="a-until" v-model="draft.until" class="input" type="date" /></div>
        <div class="field"><label for="a-key">API key 名稱</label><input id="a-key" v-model="draft.key" class="input" autocomplete="off" /></div>
        <div class="field"><label for="a-tool">動作開頭</label><input id="a-tool" v-model="draft.tool" class="input" placeholder="例如 search、propose_plan、execute" autocomplete="off" /></div>
        <div class="field">
          <label for="a-status">結果</label>
          <select id="a-status" v-model="draft.status" class="select">
            <option value="">全部</option>
            <option v-for="(l, k) in AUDIT_STATUS" :key="k" :value="k">{{ l.text }}</option>
          </select>
        </div>
        <div class="field">
          <label for="a-if">來源</label>
          <select id="a-if" v-model="draft.interface" class="select">
            <option value="agent">agent（REST 與 MCP）</option>
            <option value="">全部</option>
            <option v-for="(l, k) in AUDIT_INTERFACE" :key="k" :value="k">{{ l.text }}</option>
          </select>
        </div>
      </div>
      <div class="form-actions">
        <button type="button" class="btn btn-ghost btn-sm" @click="clear">清除條件</button>
        <button type="submit" class="btn btn-sm"><Icon name="search" :size="14" />篩選</button>
      </div>
    </div>
  </form>

  <LoadingBlock v-if="loading && !data" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <section v-else-if="data" class="card">
    <EmptyState v-if="!list.items.value.length" icon="history" title="沒有符合的紀錄" :text="applied.interface === 'agent' ? '目前只看 agent 的呼叫；來源改成「全部」可以看到網頁、CLI 與設定 App 的操作。' : '試著放寬條件或選擇更長的期間。'" />
    <DataTable v-else :columns="columns" :rows="list.items.value" :row-key="(r) => r.id" caption="agent 紀錄">
      <template #cell-ts="{ row }"><span class="path">{{ formatTime(row.ts) }}</span></template>
      <template #cell-interface="{ row }"><StatusChip :label="label(AUDIT_INTERFACE, row.interface)" /></template>
      <template #cell-api_key="{ row }"><span class="nowrap">{{ row.api_key ?? (AGENT.includes(row.interface) ? '無法辨識' : '—') }}</span></template>
      <template #cell-caller="{ row }"><span class="nowrap">{{ row.api_key ? '—' : (row.caller ?? '—') }}</span></template>
      <template #cell-tool="{ row }">{{ auditTool(row.tool) }}<div v-if="auditTool(row.tool) !== row.tool" class="mono xs muted">{{ row.tool }}</div></template>
      <template #cell-status="{ row }"><StatusChip :label="label(AUDIT_STATUS, row.status)" /></template>
      <template #cell-detail="{ row }"><span class="small prewrap">{{ detail(row) }}</span></template>
    </DataTable>
  </section>
  <p v-if="list.moreError.value" class="alert alert-danger" role="alert">{{ list.moreError.value }}</p>
  <Pager v-if="!loading && !error" :loading="list.loadingMore.value" :has-more="!!list.cursor.value" @more="list.more" />
</template>
