<script setup lang="ts">
import Msg from '@/components/Msg.vue'
import { t } from '@/i18n'
import { visible } from '@/utils/visible'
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

const columns = computed<Column[]>(() => [
  { key: 'id', label: '#' },
  { key: 'title', label: t('ui.col.title'), primary: true },
  { key: 'ops', label: t('ui.col.op') },
  { key: 'status', label: t('ui.col.status') },
  { key: 'created', label: t('ui.col.proposed'), class: 'nowrap' },
])
</script>

<template>
  <div class="page-head">
    <div>
      <h1>Plan</h1>
      <p class="sub">{{ t('ui.plans.sub') }}</p>
    </div>
    <div class="page-head-actions">
      <label class="inline-field">
        <Icon name="filter" :size="15" class="faint" />
        <span class="sr-only">{{ t('ui.col.status') }}</span>
        <select id="plan-status" class="select select-sm" :value="status" @change="setStatus">
          <option value="">{{ t('ui.plans.allStatus') }}</option>
          <option v-for="(l, k) in PLAN_STATUS" :key="k" :value="k">{{ l.text }}</option>
        </select>
      </label>
    </div>
  </div>

  <div class="alert alert-info">
    <Icon name="terminal" :size="16" />
    <span><Msg k="ui.plans.cliOnly" :params="{ command: 'fileatlas plan approve <id>' }" /></span>
  </div>

  <LoadingBlock v-if="loading" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <div v-else-if="data" class="card">
    <EmptyState v-if="!data.items.length" icon="plan" :title="status ? t('ui.plans.emptyStatus') : t('ui.plans.empty')" :text="t('ui.plans.emptyText')" />
    <DataTable v-else :columns="columns" :rows="data.items" :row-key="(p) => p.plan_id" :caption="t('ui.plans.caption')">
      <template #cell-id="{ row }"><RouterLink :to="{ name: 'plan', query: { id: String(row.plan_id) } }" class="mono">#{{ row.plan_id }}</RouterLink></template>
      <template #cell-title="{ row }">
        <RouterLink :to="{ name: 'plan', query: { id: String(row.plan_id) } }" class="strong" :class="{ muted: masked }">{{ visible(row.title, true) }}</RouterLink>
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
