<script setup lang="ts">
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
import RichText from '@/components/RichText.vue'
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
      return [{ text: '匯出腳本，檢查後自行執行', cmd: `fileatlas plan export ${n}` }]
    case 'pending_approval':
      return [
        ...(removeCount.value || permanentCount.value || replaceCount.value ? [{ text: '先在主機上看清楚會動到哪些檔案', cmd: `fileatlas plan show ${n}` }] : []),
        { text: permanentCount.value ? `核准（要輸入 DELETE ${plan.permanent_files} 才會生效）` : '核准', cmd: `fileatlas plan approve ${n}` },
        { text: '拒絕', cmd: `fileatlas plan reject ${n}` },
      ]
    case 'succeeded':
    case 'partially_done':
      return [{ text: permanentCount.value ? '還原（永久刪除的檔案無法還原）' : '還原', cmd: `fileatlas plan undo ${n}` }]
    default:
      return []
  }
})

const opCounts = computed(() => {
  const out: Record<string, number> = {}
  for (const o of p.value?.ops ?? []) out[opKey(o)] = (out[opKey(o)] ?? 0) + 1
  return out
})
const removeCount = computed(() => opCounts.value.remove ?? 0)
const replaceCount = computed(() => p.value?.ops.filter((o) => o.replace).length ?? 0)
const permanentCount = computed(() => opCounts.value.remove_permanent ?? 0)
// 還沒執行：刪除都還沒發生，後端算得出會刪除幾個檔案
const undecided = computed(() => ['suggested', 'pending_approval', 'approved'].includes(p.value?.status ?? ''))

const columns: Column[] = [
  { key: 'seq', label: '#' },
  { key: 'op', label: '操作' },
  { key: 'source', label: '來源', primary: true },
  { key: 'dest', label: '目的地' },
  { key: 'status', label: '狀態' },
]
const rowClass = (o: PlanOpView) => (o.op === 'remove' ? 'op-remove' : undefined)
</script>

<template>
  <LoadingBlock v-if="loading" :rows="8" />
  <ErrorState v-else-if="error" :message="error" :missing="missing" heading @retry="reload">
    <RouterLink class="btn btn-secondary btn-sm" :to="{ name: 'plans' }"><Icon name="chevronLeft" :size="14" />返回 Plan 列表</RouterLink>
  </ErrorState>
  <template v-else-if="p">
    <div class="page-head">
      <div class="grow stack-sm">
        <RouterLink :to="{ name: 'plans' }" class="small"><Icon name="chevronLeft" :size="14" />返回 Plan 列表</RouterLink>
        <div class="row">
          <h1><span class="mono muted">#{{ p.plan_id }}</span> <span :class="{ muted: masked }">{{ p.title }}</span></h1>
          <StatusChip :label="label(PLAN_STATUS, p.status)" size="lg" />
        </div>
      </div>
    </div>

    <div v-if="permanentCount" class="alert alert-danger" role="note">
      <Icon name="alert" :size="16" />
      <span v-if="undecided">
        <strong>這個 Plan 會永久刪除 {{ formatNumber(p.permanent_files) }} 個檔案，不經過隔離區，無法復原。</strong>
        <template v-if="p.status === 'pending_approval'">核准時必須在 CLI 輸入 <code>DELETE {{ p.permanent_files }}</code>。</template>
      </span>
      <span v-else>這個 Plan 含 {{ formatNumber(permanentCount) }} 個永久刪除操作：不經過隔離區，已刪除的檔案無法復原。</span>
    </div>
    <div v-if="removeCount || replaceCount" class="alert alert-danger" role="note">
      <Icon name="alert" :size="16" />
      <span>
        這個 Plan 含
        <template v-if="removeCount">{{ formatNumber(removeCount) }} 個移除操作</template><template v-if="removeCount && replaceCount">、</template><template v-if="replaceCount">{{ formatNumber(replaceCount) }} 個取代既有檔案的操作</template>：{{ removeCount ? (replaceCount ? '被移除的檔案與被取代的舊檔' : '檔案') : '目的地的舊檔' }}會移入隔離區（不會直接刪除），一律需要人工核准。
      </span>
    </div>

    <div class="grid-main-side">
      <section class="card" aria-labelledby="h-info">
        <div class="card-head"><Icon name="info" :size="16" class="faint" /><h2 id="h-info">內容</h2></div>
        <div class="card-body">
          <dl class="dl">
            <dt>提出時間</dt><dd class="mono small">{{ formatTime(p.created) }}</dd>
            <dt>模式</dt><dd>{{ label(PLAN_MODE, p.mode).text }}</dd>
            <dt>操作數</dt>
            <dd>
              <span class="row">
                <span v-for="(n, op) in opCounts" :key="op" class="chip" :class="label(OPS, op).tone === 'danger' ? 'tone-danger' : 'tone-neutral'">{{ label(OPS, op).text }} {{ formatNumber(n) }}</span>
                <span v-if="!p.ops.length" class="muted">0</span>
              </span>
            </dd>
            <dt>理由</dt>
            <dd>
              <span v-if="masked" class="muted">masked 帳號看不到標題與理由</span>
              <span v-else-if="p.rationale" class="prewrap">{{ p.rationale }}</span>
              <span v-else class="muted">—</span>
            </dd>
          </dl>
        </div>
      </section>

      <section class="card" aria-labelledby="h-next">
        <div class="card-head"><Icon name="terminal" :size="16" class="faint" /><h2 id="h-next">下一步（在主機執行）</h2></div>
        <div class="card-body stack">
          <p v-if="p.next_step" class="small"><RichText :text="p.next_step" /></p>
          <p v-else class="small muted">這個 Plan 目前沒有需要人處理的步驟。</p>
          <div v-for="c in commands" :key="c.cmd" class="stack-sm">
            <span class="xs muted">{{ c.text }}</span>
            <CommandBox :command="c.cmd" />
          </div>
          <p class="xs muted">核准、拒絕、執行、還原只能在主機的 CLI 進行；網頁不提供這些操作。</p>
        </div>
      </section>
    </div>

    <section class="card" aria-labelledby="h-ops">
      <div class="card-head"><Icon name="plan" :size="16" class="faint" /><h2 id="h-ops">操作清單</h2><span class="meta">{{ formatNumber(p.ops.length) }} 項</span></div>
      <EmptyState v-if="!p.ops.length" icon="plan" title="沒有操作" />
      <DataTable v-else :columns="columns" :rows="p.ops" :row-key="(o) => o.seq" :row-class="rowClass" caption="操作清單">
        <template #cell-seq="{ row }"><span class="mono small muted">#{{ row.seq }}</span></template>
        <template #cell-op="{ row }">
          <span class="chip" :class="`tone-${label(OPS, opKey(row)).tone}`">
            <Icon v-if="row.op === 'remove'" name="alert" :size="13" />{{ label(OPS, opKey(row)).text }}
          </span>
          <span v-if="row.replace" class="chip tone-warning"><Icon name="alert" :size="13" />{{ label(OPS, 'replace').text }}</span>
        </template>
        <template #cell-source="{ row }"><span class="path">{{ row.source || '—' }}</span></template>
        <template #cell-dest="{ row }">
          <span v-if="row.op === 'remove'" class="small muted">{{ row.permanent ? '無（直接刪除）' : '隔離區' }}</span>
          <span v-else class="path">{{ row.dest || '—' }}</span>
        </template>
        <template #cell-status="{ row }">
          <StatusChip :label="label(OP_STATUS, row.status)" />
          <div v-if="row.error" class="err-text">{{ row.error }}</div>
        </template>
      </DataTable>
    </section>
  </template>
</template>
