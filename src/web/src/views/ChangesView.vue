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
import { CHANGE, label, MOVE_METHOD } from '@/utils/labels'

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
const summary = ref<Record<string, number>>({})

const list = useCursorList<ChangeItem>((cursor) =>
  api.get<ChangesResponse>(targetPath(target, '/changes'), { since: since.value, cursor }),
)
const { error, loading, reload } = useLoader(days, async () => {
  const res = await api.get<ChangesResponse>(targetPath(target, '/changes'), { since: since.value })
  summary.value = res.summary
  list.reset(res)
  return res
})

const ORDER = ['added', 'modified', 'moved', 'deleted', 'metadata']
const summaryItems = computed(() =>
  Object.entries(summary.value).sort(([a], [b]) => ORDER.indexOf(a) - ORDER.indexOf(b)),
)

function setDays(ev: Event): void {
  router.push({ name: 'changes', query: { days: (ev.target as HTMLSelectElement).value } })
}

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
    <div v-if="summaryItems.length" class="row" aria-label="變更統計">
      <span v-for="[k, n] in summaryItems" :key="k" class="chip chip-lg" :class="`tone-${label(CHANGE, k).tone}`">
        <span class="dot" aria-hidden="true"></span>{{ label(CHANGE, k).text }} {{ formatNumber(n) }}
      </span>
    </div>
    <div v-if="masked" class="alert alert-warning"><Icon name="eyeOff" :size="16" /><span>masked：搬移只顯示目前的假名路徑，不顯示原路徑。</span></div>

    <div class="card">
      <EmptyState v-if="!list.items.value.length" icon="history" title="這段期間沒有變更" text="試著選擇更長的期間。" />
      <DataTable v-else :columns="columns" :rows="list.items.value" :row-key="(_, i) => i" caption="變更紀錄">
        <template #cell-at="{ row }"><span class="mono small">{{ formatTime(row.at) }}</span></template>
        <template #cell-change="{ row }"><StatusChip :label="label(CHANGE, row.change)" /></template>
        <template #cell-path="{ row }">
          <span class="name-cell">
            <Icon :name="row.kind === 'dir' ? 'folder' : 'file'" :class="row.kind === 'dir' ? 'icon-dir' : 'icon-file'" />
            <span class="path">
              <template v-if="row.change === 'moved' && row.old_path"><span class="muted">{{ row.old_path }}</span> <span class="arrow">→</span> </template>{{ row.path }}
              <span v-if="row.children_moved" class="xs muted">（含 {{ formatNumber(row.children_moved) }} 個子項）</span>
              <span v-if="row.method" class="xs muted">（{{ label(MOVE_METHOD, row.method).text }}）</span>
            </span>
          </span>
        </template>
        <template #cell-size="{ row }">{{ row.kind === 'dir' ? '資料夾' : formatBytes(row.size) }}</template>
      </DataTable>
    </div>
    <p v-if="list.moreError.value" class="alert alert-danger" role="alert">{{ list.moreError.value }}</p>
    <Pager :loading="list.loadingMore.value" :has-more="!!list.cursor.value" @more="list.more" />
  </template>
</template>
