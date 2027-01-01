<script setup lang="ts">
import Msg from '@/components/Msg.vue'
import { t } from '@/i18n'
import { visible, visibleLines } from '@/utils/visible'
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { api, targetPath } from '@/api/client'
import type { PlanDetail, PlanOpView } from '@/api/types'
import CommandBox from '@/components/CommandBox.vue'
import DataTable, { type Column } from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import NameText from '@/components/NameText.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import { useSession } from '@/composables/useSession'
import { formatNumber, formatTime } from '@/utils/format'
import { label, OP_STATUS, opKey, OPS, PLAN_MODE, PLAN_STATUS } from '@/utils/labels'

const route = useRoute()
const { state, masked } = useSession()
const target = state.target as string
const id = computed(() => String(route.query.id ?? ''))

const { data: p, error, missing, loading, reload } = useLoader(id, () =>
  api.get<PlanDetail>(targetPath(target, `/plans/${encodeURIComponent(id.value)}`)),
)

// 依狀態給出對應的 CLI 指令（只顯示供複製；網頁不執行任何動作）
const commands = computed<{ text: string; cmd: string }[]>(() => {
  const plan = p.value
  if (!plan) return []
  const n = plan.plan_id
  switch (plan.status) {
    case 'suggested':
      return [{ text: t('ui.plan.cmd.export'), cmd: `fileatlas plan export ${n}` }]
    case 'pending_approval':
      return [
        ...(removeCount.value || permanentCount.value || replaceCount.value ? [{ text: t('ui.plan.cmd.show'), cmd: `fileatlas plan show ${n}` }] : []),
        { text: permanentCount.value ? t('ui.plan.cmd.approvePhrase', { phrase: plan.approval_phrase }) : t('ui.plan.cmd.approve'), cmd: `fileatlas plan approve ${n}` },
        { text: t('ui.plan.cmd.reject'), cmd: `fileatlas plan reject ${n}` },
      ]
    case 'succeeded':
    case 'partially_done':
      return [{ text: permanentCount.value ? t('ui.plan.cmd.undoPermanent') : t('ui.plan.cmd.undo'), cmd: `fileatlas plan undo ${n}` }]
    default:
      return []
  }
})

const planned = computed(() => p.value?.ops.filter((o) => o.status !== 'cancelled') ?? []) // 使用者取消的不會執行
const opCounts = computed(() => {
  const out: Record<string, number> = {}
  for (const o of planned.value) out[opKey(o)] = (out[opKey(o)] ?? 0) + 1
  return out
})
const removeCount = computed(() => opCounts.value.remove ?? 0)
const replaceCount = computed(() => planned.value.filter((o) => o.replace).length)
const permanentCount = computed(() => opCounts.value.remove_permanent ?? 0)
// 還沒執行：刪除都還沒發生，後端算得出會刪除幾個檔案
const undecided = computed(() => ['suggested', 'pending_approval', 'approved'].includes(p.value?.status ?? ''))

// 後端的 next_step 是給 agent 看的繁體中文；網頁依狀態改用介面語言的說明
const nextStep = computed(() => {
  switch (p.value?.status) {
    case 'suggested':
      return 'suggested'
    case 'pending_approval':
      return permanentCount.value ? 'pendingPermanent' : 'pending'
    case 'approved':
      return 'approved'
    default:
      return null
  }
})
const unchecked = computed(() => masked.value && nextStep.value !== null && nextStep.value !== 'approved' && Boolean(opCounts.value.mkdir || opCounts.value.rename))

const columns = computed<Column[]>(() => [
  { key: 'seq', label: '#' },
  { key: 'op', label: t('ui.col.op') },
  { key: 'source', label: t('ui.col.source'), primary: true },
  { key: 'dest', label: t('ui.col.dest') },
  { key: 'status', label: t('ui.col.status') },
])
const rowClass = (o: PlanOpView) => (o.op === 'remove' ? 'op-remove' : undefined)
</script>

<template>
  <LoadingBlock v-if="loading" :rows="8" />
  <ErrorState v-else-if="error" :message="error" :missing="missing" heading @retry="reload">
    <RouterLink class="btn btn-secondary btn-sm" :to="{ name: 'plans' }"><Icon name="chevronLeft" :size="14" />{{ t('ui.plan.back') }}</RouterLink>
  </ErrorState>
  <template v-else-if="p">
    <div class="page-head">
      <div class="grow stack-sm">
        <RouterLink :to="{ name: 'plans' }" class="small"><Icon name="chevronLeft" :size="14" />{{ t('ui.plan.back') }}</RouterLink>
        <div class="row">
          <h1><span class="mono muted">#{{ p.plan_id }}</span> <span :class="{ muted: masked }">{{ visible(p.title, true) }}</span></h1>
          <StatusChip :label="label(PLAN_STATUS, p.status)" size="lg" />
        </div>
      </div>
    </div>

    <div v-if="permanentCount" class="alert alert-danger" role="note">
      <Icon name="alert" :size="16" />
      <span v-if="undecided">
        <strong>{{ t('ui.plan.permanentWarning', { count: p.permanent_files ?? 0 }) }}</strong>{{ ' ' }}
        <Msg v-if="p.status === 'pending_approval'" k="ui.plan.permanentPhrase" :params="{ phrase: p.approval_phrase }" />
      </span>
      <span v-else>{{ t('ui.plan.permanentDecided', { count: permanentCount }) }}</span>
    </div>
    <div v-if="removeCount || replaceCount" class="alert alert-danger" role="note">
      <Icon name="alert" :size="16" />
      <span v-if="removeCount && replaceCount">{{ t('ui.plan.removeAndReplace', { removes: formatNumber(removeCount), replaces: formatNumber(replaceCount) }) }}</span>
      <span v-else-if="removeCount">{{ t('ui.plan.removeOnly', { count: removeCount }) }}</span>
      <span v-else>{{ t('ui.plan.replaceOnly', { count: replaceCount }) }}</span>
    </div>

    <div class="grid-main-side">
      <section class="card" aria-labelledby="h-info">
        <div class="card-head"><Icon name="info" :size="16" class="faint" /><h2 id="h-info">{{ t('ui.col.content') }}</h2></div>
        <div class="card-body">
          <dl class="dl">
            <dt>{{ t('ui.col.proposed') }}</dt><dd class="mono small">{{ formatTime(p.created) }}</dd>
            <dt>{{ t('ui.col.mode') }}</dt><dd>{{ label(PLAN_MODE, p.mode).text }}</dd>
            <dt>{{ t('ui.plan.opCount') }}</dt>
            <dd>
              <span class="row">
                <span v-for="(n, op) in opCounts" :key="op" class="chip" :class="label(OPS, op).tone === 'danger' ? 'tone-danger' : 'tone-neutral'">{{ label(OPS, op).text }} {{ formatNumber(n) }}</span>
                <span v-if="!p.ops.length" class="muted">0</span>
              </span>
            </dd>
            <dt>{{ t('ui.plan.rationale') }}</dt>
            <dd>
              <span v-if="masked" class="muted">{{ t('ui.plan.maskedRationale') }}</span>
              <span v-else-if="p.rationale" class="prewrap">{{ visibleLines(p.rationale) }}</span>
              <span v-else class="muted">—</span>
            </dd>
          </dl>
        </div>
      </section>

      <section class="card" aria-labelledby="h-next">
        <div class="card-head"><Icon name="terminal" :size="16" class="faint" /><h2 id="h-next">{{ t('ui.plan.next') }}</h2></div>
        <div class="card-body stack">
          <p v-if="nextStep" class="small"><Msg :k="`ui.plan.nextStep.${nextStep}`" :params="{ phrase: p.approval_phrase }" /></p>
          <p v-else class="small muted">{{ t('ui.plan.noNext') }}</p>
          <p v-if="unchecked" class="small muted">{{ t('ui.plan.nextStep.unchecked') }}</p>
          <div v-for="c in commands" :key="c.cmd" class="stack-sm">
            <span class="xs muted">{{ c.text }}</span>
            <CommandBox :command="c.cmd" />
          </div>
          <p class="xs muted">{{ t('ui.plan.cliOnly') }}</p>
        </div>
      </section>
    </div>

    <section class="card" aria-labelledby="h-ops">
      <div class="card-head"><Icon name="plan" :size="16" class="faint" /><h2 id="h-ops">{{ t('ui.plan.ops') }}</h2><span class="meta">{{ t('ui.plan.items', { count: p.ops.length }) }}</span></div>
      <EmptyState v-if="!p.ops.length" icon="plan" :title="t('ui.plan.noOps')" />
      <DataTable v-else :columns="columns" :rows="p.ops" :row-key="(o) => o.seq" :row-class="rowClass" :caption="t('ui.plan.ops')">
        <template #cell-seq="{ row }"><span class="mono small muted">#{{ row.seq }}</span></template>
        <template #cell-op="{ row }">
          <span class="chip" :class="`tone-${label(OPS, opKey(row)).tone}`">
            <Icon v-if="row.op === 'remove'" name="alert" :size="13" />{{ label(OPS, opKey(row)).text }}
          </span>
          <span v-if="row.replace" class="chip tone-warning"><Icon name="alert" :size="13" />{{ label(OPS, 'replace').text }}</span>
        </template>
        <template #cell-source="{ row }"><span class="path"><NameText :text="row.source || '—'" /></span></template>
        <template #cell-dest="{ row }">
          <span v-if="row.op === 'remove'" class="small muted">{{ row.permanent ? t('ui.plan.destNone') : t('ui.plan.destQuarantine') }}</span>
          <span v-else class="path"><NameText :text="row.dest || '—'" /></span>
        </template>
        <template #cell-status="{ row }">
          <StatusChip :label="label(OP_STATUS, row.status)" />
          <div v-if="row.error" class="err-text prewrap">{{ visible(row.error, true) }}</div>
        </template>
      </DataTable>
    </section>
  </template>
</template>
