<script setup lang="ts">
import { computed } from 'vue'
import { api, targetPath } from '@/api/client'
import type { ScanStatusResponse, StatsResponse } from '@/api/types'
import CommandBox from '@/components/CommandBox.vue'
import DataTable, { type Column } from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import EntryLink from '@/components/EntryLink.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import { useSession } from '@/composables/useSession'
import { formatBytes, formatNumber, formatRelative, formatTime } from '@/utils/format'
import { label, SCAN_MODE, SCAN_STATUS, SCAN_TRIGGER } from '@/utils/labels'

const { state } = useSession()
const target = state.target as string

const { data, error, loading, reload } = useLoader(
  () => target,
  async () => {
    const [stats, scan] = await Promise.all([
      api.get<StatsResponse>(targetPath(target, '/stats')),
      api.get<ScanStatusResponse>(targetPath(target, '/scan-status')),
    ])
    return { stats, scan }
  },
)

const stats = computed(() => data.value?.stats ?? null)
const scan = computed(() => data.value?.scan ?? null)
const maxType = computed(() => Math.max(1, ...(stats.value?.by_type ?? []).map((t) => t.size)))
const lastRun = computed(() => scan.value?.runs[0] ?? null)
// 安全閥擋下的刪除只能由最新一筆 run 在 CLI 核准或丟棄（surveyor/runs.py）
const suspiciousRun = computed(() => (lastRun.value?.status === 'suspicious' ? lastRun.value : null))
const runCommands = computed(() => {
  const n = suspiciousRun.value?.id
  if (n === undefined) return []
  return [
    { text: '查看刪除候選', cmd: `fileatlas runs show ${n}` },
    { text: '核准（從索引移除）', cmd: `fileatlas runs approve ${n}` },
    { text: '丟棄（索引維持原狀）', cmd: `fileatlas runs reject ${n}` },
  ]
})

const largestCols: Column[] = [
  { key: 'path', label: '路徑', primary: true },
  { key: 'size', label: '大小', num: true },
]
const staleCols: Column[] = [
  { key: 'path', label: '路徑', primary: true },
  { key: 'modified', label: '修改時間', class: 'nowrap', hideMobile: true },
  { key: 'size', label: '大小', num: true },
]
const runCols: Column[] = [
  { key: 'id', label: '#' },
  { key: 'status', label: '狀態' },
  { key: 'mode', label: '模式' },
  { key: 'trigger', label: '觸發' },
  { key: 'started', label: '開始', class: 'nowrap' },
  { key: 'scanned', label: '掃描數', num: true },
  { key: 'delta', label: '變動', num: true },
  { key: 'errors', label: '錯誤', num: true },
]
</script>

<template>
  <div class="page-head">
    <div>
      <h1>統計與掃描</h1>
      <p class="sub">容量分布、最大的檔案與最近的掃描狀態。</p>
    </div>
  </div>

  <LoadingBlock v-if="loading" :rows="8" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <template v-else-if="stats && scan">
    <div class="kpis">
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="file" :size="16" /></span>檔案數</div>
        <div class="kpi-value">{{ formatNumber(stats.summary.files) }}</div>
        <div class="kpi-sub">整個 target</div>
      </div>
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="folder" :size="16" /></span>資料夾數</div>
        <div class="kpi-value">{{ formatNumber(stats.summary.dirs) }}</div>
        <div class="kpi-sub">整個 target</div>
      </div>
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="hardDrive" :size="16" /></span>總容量</div>
        <div class="kpi-value">{{ formatBytes(stats.summary.size) }}</div>
        <div class="kpi-sub">整個 target</div>
      </div>
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="clock" :size="16" /></span>{{ stats.stale.older_than_days }} 天未修改</div>
        <div class="kpi-value">{{ formatBytes(stats.stale.size) }}</div>
        <div class="kpi-sub">{{ formatNumber(stats.stale.files) }} 檔</div>
      </div>
    </div>

    <div class="grid-2">
      <section class="card" aria-labelledby="h-type">
        <div class="card-head"><Icon name="chart" :size="16" class="faint" /><h2 id="h-type">依副檔名（容量）</h2><span class="meta">前 {{ stats.by_type.length }} 名</span></div>
        <div class="card-body">
          <EmptyState v-if="!stats.by_type.length" icon="chart" title="沒有檔案" />
          <div v-else class="bars">
            <div v-for="t in stats.by_type" :key="t.ext" class="bar-row">
              <span class="bar-label" :title="t.ext">{{ t.ext }}</span>
              <div class="bar-track" role="presentation"><div class="bar-fill" :style="{ width: `${Math.max(1, Math.round((t.size / maxType) * 100))}%` }"></div></div>
              <span class="bar-value">{{ formatBytes(t.size) }}<small>{{ formatNumber(t.files) }} 檔</small></span>
            </div>
          </div>
        </div>
      </section>

      <section class="card" aria-labelledby="h-largest">
        <div class="card-head"><Icon name="file" :size="16" class="faint" /><h2 id="h-largest">最大的檔案</h2></div>
        <EmptyState v-if="!stats.largest.length" icon="file" title="沒有檔案" />
        <DataTable v-else :columns="largestCols" :rows="stats.largest" :row-key="(f) => f.id" caption="最大的檔案">
          <template #cell-path="{ row }"><EntryLink :entry="row" /></template>
          <template #cell-size="{ row }">{{ formatBytes(row.size) }}</template>
        </DataTable>
      </section>
    </div>

    <section class="card" aria-labelledby="h-stale">
      <div class="card-head">
        <Icon name="clock" :size="16" class="faint" /><h2 id="h-stale">超過 {{ stats.stale.older_than_days }} 天未修改的最大檔案</h2>
        <span class="meta">共 {{ formatNumber(stats.stale.files) }} 檔</span>
      </div>
      <EmptyState v-if="!stats.stale.largest.length" icon="clock" :title="`沒有超過 ${stats.stale.older_than_days} 天未修改的檔案`" />
      <DataTable v-else :columns="staleCols" :rows="stats.stale.largest" :row-key="(f) => f.id" caption="久未修改的最大檔案">
        <template #cell-path="{ row }"><EntryLink :entry="row" /></template>
        <template #cell-modified="{ row }"><span class="mono small">{{ formatTime(row.modified) }}</span></template>
        <template #cell-size="{ row }">{{ formatBytes(row.size) }}</template>
      </DataTable>
    </section>

    <section v-if="suspiciousRun" class="card" aria-labelledby="h-suspicious">
      <div class="card-head"><Icon name="alert" :size="16" class="faint" /><h2 id="h-suspicious">掃描 #{{ suspiciousRun.id }} 待人工確認</h2></div>
      <div class="card-body stack">
        <div class="alert alert-warning">
          <Icon name="alert" :size="16" />
          <span>這次掃描發現 {{ formatNumber(suspiciousRun.pending_deletions) }} 項刪除，超過安全閥門檻，尚未套用到索引。確認檔案真的被刪除後再核准；核准只影響索引，不會動到實際檔案。</span>
        </div>
        <div v-for="c in runCommands" :key="c.cmd" class="stack-sm">
          <span class="xs muted">{{ c.text }}</span>
          <CommandBox :command="c.cmd" />
        </div>
      </div>
    </section>

    <section class="card" aria-labelledby="h-runs">
      <div class="card-head">
        <Icon name="refresh" :size="16" class="faint" /><h2 id="h-runs">最近的掃描</h2>
        <span v-if="lastRun" class="meta">上次開始於 {{ formatRelative(lastRun.started) }}</span>
      </div>
      <EmptyState v-if="!scan.runs.length" icon="refresh" title="還沒有掃描紀錄" text="掃描由主機上的排程或 CLI 觸發，網頁無法觸發掃描。" />
      <DataTable v-else :columns="runCols" :rows="scan.runs" :row-key="(r) => r.id" caption="最近的掃描">
        <template #cell-id="{ row }"><span class="mono small">#{{ row.id }}</span></template>
        <template #cell-status="{ row }">
          <StatusChip :label="label(SCAN_STATUS, row.status)" />
          <p v-if="row.notes" class="xs muted prewrap">{{ row.notes }}</p>
        </template>
        <template #cell-mode="{ row }">{{ label(SCAN_MODE, row.mode).text }}</template>
        <template #cell-trigger="{ row }">{{ label(SCAN_TRIGGER, row.trigger).text }}</template>
        <template #cell-started="{ row }"><span class="mono small">{{ formatTime(row.started) }}</span></template>
        <template #cell-scanned="{ row }">{{ formatNumber(row.scanned) }}</template>
        <template #cell-delta="{ row }">
          <span class="row">
            <span class="chip tone-success" :title="`新增 ${row.added}`">+{{ formatNumber(row.added) }}</span>
            <span class="chip tone-info" :title="`修改 ${row.modified}`">~{{ formatNumber(row.modified) }}</span>
            <span class="chip tone-accent" :title="`搬移 ${row.moved}`">→{{ formatNumber(row.moved) }}</span>
            <span class="chip tone-danger" :title="`刪除 ${row.deleted}`">−{{ formatNumber(row.deleted) }}</span>
            <span v-if="row.pending_deletions" class="chip tone-warning">待確認刪除 {{ formatNumber(row.pending_deletions) }}</span>
          </span>
        </template>
        <template #cell-errors="{ row }"><span :class="row.errors ? 'strong' : 'muted'">{{ formatNumber(row.errors) }}</span></template>
      </DataTable>
    </section>

    <section v-if="scan.latest_errors.length" class="card" aria-labelledby="h-errs">
      <div class="card-head"><Icon name="alert" :size="16" class="faint" /><h2 id="h-errs">最近一次掃描的錯誤</h2><span class="meta">{{ scan.latest_errors.length }} 筆</span></div>
      <ul class="file-list">
        <li v-for="(e, i) in scan.latest_errors" :key="i" class="stack-sm">
          <div class="row">
            <span class="chip tone-danger">{{ e.type }}</span>
            <span class="path">{{ e.path || '(已不存在)' }}</span>
          </div>
          <p v-if="e.message" class="xs muted">{{ e.message }}</p>
        </li>
      </ul>
    </section>
  </template>
</template>
