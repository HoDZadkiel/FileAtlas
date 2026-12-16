<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, targetPath } from '@/api/client'
import type { ChangeItem, ChangesResponse } from '@/api/types'
import DataTable, { type Column } from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import Pager from '@/components/Pager.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useCursorList, useLoader } from '@/composables/useLoader'
import { useSession } from '@/composables/useSession'
import { formatBytes, formatNumber, formatTime } from '@/utils/format'
import { CHANGE, changeLabel, label, MOVE_METHOD } from '@/utils/labels'

const route = useRoute()
const router = useRouter()
const { state, masked } = useSession()
const target = state.target as string
const DAYS = [1, 7, 30, 90, 365]
const days = computed(() => {
  const n = Number(route.query.days ?? 7)
  return Number.isFinite(n) && n > 0 ? n : 7
})
const since = computed(() => new Date(Date.now() - days.value * 86400000).toISOString())
const type = computed(() => (typeof route.query.type === 'string' ? route.query.type : ''))
const firstScan = computed(() => route.query.first === '1')
const summary = ref<Record<string, number>>({})
const hiddenFirst = ref(0)

const fetchChanges = (change: string, cursor: string | null = null) =>
  api.get<ChangesResponse>(targetPath(target, '/changes'), {
    since: since.value, change, cursor, first_scan: firstScan.value ? 'true' : null,
  })

const list = useCursorList<ChangeItem>((cursor) =>
  fetchChanges(type.value, cursor),
)
const { error, loading, reload } = useLoader(() => [days.value, type.value, firstScan.value], async () => {
  // 篩選類型時另外取一次全部類型的統計，其他標籤的數量才不會消失
  const [res, all] = await Promise.all([fetchChanges(type.value), type.value ? fetchChanges('') : null])
  summary.value = (all ?? res).summary
  hiddenFirst.value = res.first_scan_hidden ?? 0
  list.reset(res)
  return res
})

const ORDER = ['added', 'modified', 'moved', 'deleted', 'quarantined', 'meta_changed']
const summaryItems = computed(() =>
  Object.entries(summary.value).sort(([a], [b]) => ORDER.indexOf(a) - ORDER.indexOf(b)),
)

const total = computed(() => Object.values(summary.value).reduce((a, b) => a + b, 0))

/** 目前的條件改掉其中幾個之後的網址。 */
function link(patch: { days?: string; type?: string; first?: boolean }) {
  const t = patch.type ?? type.value
  return {
    name: 'changes',
    query: { days: patch.days ?? String(days.value), ...(t ? { type: t } : {}), ...((patch.first ?? firstScan.value) ? { first: '1' } : {}) },
  }
}

function setDays(ev: Event): void {
  router.push(link({ days: (ev.target as HTMLSelectElement).value }))
}

// 依掃描批次（或執行的 Plan）分組；清單由新到舊，同一批是連續的
const groups = computed(() => {
  const out: { key: string; run: number | null; plan: number | null; at: string | null; items: ChangeItem[] }[] = []
  for (const c of list.items.value) {
    const last = out[out.length - 1]
    if (last && last.run === c.run_id && last.plan === c.plan_id) last.items.push(c)
    else out.push({ key: `${out.length}`, run: c.run_id, plan: c.plan_id, at: c.at, items: [c] })
  }
  return out
})

const columns: Column[] = [
  { key: 'at', label: '時間', class: 'nowrap' },
  { key: 'change', label: '類型' },
  { key: 'path', label: '路徑', primary: true },
  { key: 'size', label: '大小', num: true },
]
</script>

<template>
  <div class="page-head">
    <div>
      <h1>變更歷史</h1>
      <p class="sub">掃描比對出的新增、修改、搬移與刪除。</p>
    </div>
    <div class="page-head-actions">
      <label class="inline-field">
        <Icon name="calendar" :size="15" class="faint" />
        <span class="sr-only">期間</span>
        <select id="days" class="select select-sm" :value="String(days)" @change="setDays">
          <option v-for="d in DAYS" :key="d" :value="String(d)">最近 {{ d }} 天</option>
          <option v-if="!DAYS.includes(days)" :value="String(days)">最近 {{ days }} 天</option>
        </select>
      </label>
    </div>
  </div>

  <LoadingBlock v-if="loading" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <template v-else>
    <nav v-if="summaryItems.length" class="row" aria-label="依類型篩選">
      <RouterLink id="type-all" :to="link({ type: '' })" class="chip chip-lg chip-link tone-neutral" :aria-current="type ? undefined : 'true'">全部 {{ formatNumber(total) }}</RouterLink>
      <RouterLink v-for="[k, n] in summaryItems" :id="`type-${k}`" :key="k" :to="link({ type: k })" class="chip chip-lg chip-link" :class="`tone-${label(CHANGE, k).tone}`" :aria-current="type === k ? 'true' : undefined">
        <span class="dot" aria-hidden="true"></span>{{ k === 'moved' ? '搬移／改名' : label(CHANGE, k).text }} {{ formatNumber(n) }}
      </RouterLink>
    </nav>
    <p v-if="hiddenFirst" class="small muted">
      已隱藏首次掃描建立的 {{ formatNumber(hiddenFirst) }} 筆基準紀錄。<RouterLink id="first-scan" :to="link({ first: true })">顯示</RouterLink>
    </p>
    <p v-else-if="firstScan" class="small muted">包含首次掃描建立的基準紀錄。<RouterLink id="first-scan" :to="link({ first: false })">隱藏</RouterLink></p>
    <div v-if="masked" class="alert alert-warning"><Icon name="eyeOff" :size="16" /><span>masked：搬移只顯示目前的假名路徑，不顯示原路徑。</span></div>

    <div v-if="!list.items.value.length" class="card">
      <EmptyState icon="history" :title="type ? '這段期間沒有這個類型的變更' : '這段期間沒有變更'" text="試著選擇更長的期間。" />
    </div>
    <section v-for="g in groups" :key="g.key" class="card" :aria-labelledby="`h-group-${g.key}`">
      <div class="card-head">
        <Icon :name="g.plan ? 'plan' : 'refresh'" :size="16" class="faint" />
        <h2 :id="`h-group-${g.key}`">
          <template v-if="g.plan">由 <RouterLink :to="{ name: 'plan', query: { id: String(g.plan) } }">Plan #{{ g.plan }}</RouterLink> 執行</template>
          <template v-else>掃描 #{{ g.run }}</template>
        </h2>
        <span class="meta">{{ formatTime(g.at) }}</span>
      </div>
      <DataTable :columns="columns" :rows="g.items" :row-key="(_, i) => i" :caption="g.plan ? `Plan #${g.plan} 的變更` : `掃描 #${g.run} 的變更`">
        <template #cell-at="{ row }"><span class="mono small">{{ formatTime(row.at) }}</span></template>
        <template #cell-change="{ row }"><StatusChip :label="changeLabel(row)" /></template>
        <template #cell-path="{ row }">
          <span class="name-cell">
            <Icon :name="row.kind === 'dir' ? 'folder' : 'file'" :class="row.kind === 'dir' ? 'icon-dir' : 'icon-file'" />
            <span class="path">
              <template v-if="row.change === 'moved' && row.old_path"><span class="muted">{{ row.old_path }}</span><span class="arrow">→</span></template>{{ row.path }}
              <span v-if="row.children_moved" class="xs muted">（含 {{ formatNumber(row.children_moved) }} 個子項）</span>
              <span v-if="row.method && row.method !== 'executor'" class="xs muted">（{{ label(MOVE_METHOD, row.method).text }}）</span>
            </span>
          </span>
        </template>
        <template #cell-size="{ row }">{{ row.kind === 'dir' ? '資料夾' : formatBytes(row.size) }}</template>
      </DataTable>
    </section>
    <p v-if="list.moreError.value" class="alert alert-danger" role="alert">{{ list.moreError.value }}</p>
    <Pager :loading="list.loadingMore.value" :has-more="!!list.cursor.value" @more="list.more" />
  </template>
</template>
