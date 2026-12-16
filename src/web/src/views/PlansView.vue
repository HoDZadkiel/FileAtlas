<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, targetPath } from '@/api/client'
import type { PlansResponse, PlanSummary } from '@/api/types'
import DataTable, { type Column } from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import { useSession } from '@/composables/useSession'
import { formatNumber, formatTime } from '@/utils/format'
import { label, OPS, PLAN_STATUS } from '@/utils/labels'

const route = useRoute()
const router = useRouter()
const { state, masked } = useSession()
const target = state.target as string
const status = computed(() => (typeof route.query.status === 'string' ? route.query.status : ''))

const { data, error, loading, reload } = useLoader(status, () =>
  api.get<PlansResponse>(targetPath(target, '/plans'), { status: status.value || null }),
)

function setStatus(ev: Event): void {
  const v = (ev.target as HTMLSelectElement).value
  router.push({ name: 'plans', query: v ? { status: v } : {} })
}

/** 永久刪除與移入隔離區分開計數。 */
function opCounts(p: PlanSummary): [string, number][] {
  const n = p.permanent ?? 0
  const out = Object.entries(p.ops).map(([op, c]): [string, number] => [op, op === 'remove' ? c - n : c])
  if (n) out.unshift(['remove_permanent', n])
  if (p.replace) out.push(['replace', p.replace])
  return out.filter(([, c]) => c > 0)
}

const columns: Column[] = [
  { key: 'id', label: '#' },
  { key: 'title', label: '標題', primary: true },
  { key: 'ops', label: '操作' },
  { key: 'status', label: '狀態' },
  { key: 'created', label: '提出時間', class: 'nowrap' },
]
</script>

<template>
  <div class="page-head">
    <div>
      <h1>Plan</h1>
      <p class="sub">agent 提出的檔案變更計畫，只能查看。</p>
    </div>
    <div class="page-head-actions">
      <label class="inline-field">
        <Icon name="filter" :size="15" class="faint" />
        <span class="sr-only">狀態</span>
        <select id="plan-status" class="select select-sm" :value="status" @change="setStatus">
          <option value="">全部狀態</option>
          <option v-for="(l, k) in PLAN_STATUS" :key="k" :value="k">{{ l.text }}</option>
        </select>
      </label>
    </div>
  </div>

  <div class="alert alert-info">
    <Icon name="terminal" :size="16" />
    <span>核准、拒絕、執行、還原都要在主機上用 CLI，例如 <code>fileatlas plan approve &lt;id&gt;</code>。網頁不提供任何寫入操作。</span>
  </div>

  <LoadingBlock v-if="loading" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <div v-else-if="data" class="card">
    <EmptyState v-if="!data.items.length" icon="plan" :title="status ? '沒有這個狀態的 Plan' : '沒有 Plan'" text="agent 透過 MCP 或 REST 提出 Plan 後會出現在這裡。" />
    <DataTable v-else :columns="columns" :rows="data.items" :row-key="(p) => p.plan_id" caption="Plan 列表">
      <template #cell-id="{ row }"><RouterLink :to="{ name: 'plan', query: { id: String(row.plan_id) } }" class="mono">#{{ row.plan_id }}</RouterLink></template>
      <template #cell-title="{ row }">
        <RouterLink :to="{ name: 'plan', query: { id: String(row.plan_id) } }" class="strong" :class="{ muted: masked }">{{ row.title }}</RouterLink>
      </template>
      <template #cell-ops="{ row }">
        <span class="row">
          <span v-for="[op, n] in opCounts(row)" :key="op" class="chip" :class="`tone-${['danger', 'warning'].includes(label(OPS, op).tone) ? label(OPS, op).tone : 'neutral'}`">{{ label(OPS, op).text }} {{ formatNumber(n) }}</span>
          <span v-if="!Object.keys(row.ops).length" class="muted">—</span>
        </span>
      </template>
      <template #cell-status="{ row }"><StatusChip :label="label(PLAN_STATUS, row.status)" /></template>
      <template #cell-created="{ row }"><span class="mono small">{{ formatTime(row.created) }}</span></template>
    </DataTable>
  </div>
</template>
