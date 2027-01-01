<script setup lang="ts">
import { t } from '@/i18n'
import { visible, visibleLines } from '@/utils/visible'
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
import NameText from '@/components/NameText.vue'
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
const maxType = computed(() => Math.max(1, ...(stats.value?.by_type ?? []).map((x) => x.size)))
const lastRun = computed(() => scan.value?.runs[0] ?? null)
// 安全閥擋下的刪除只能由最新一筆 run 在 CLI 核准或丟棄（surveyor/runs.py）
const suspiciousRun = computed(() => (lastRun.value?.status === 'suspicious' ? lastRun.value : null))
const runCommands = computed(() => {
  const n = suspiciousRun.value?.id
  if (n === undefined) return []
  return [
    { text: t('ui.stats.cmdShow'), cmd: `fileatlas runs show ${n}` },
    { text: t('ui.stats.cmdApprove'), cmd: `fileatlas runs approve ${n}` },
    { text: t('ui.stats.cmdReject'), cmd: `fileatlas runs reject ${n}` },
  ]
})

const largestCols = computed<Column[]>(() => [
  { key: 'path', label: t('ui.col.path'), primary: true },
  { key: 'size', label: t('ui.col.size'), num: true },
])
const staleCols = computed<Column[]>(() => [
  { key: 'path', label: t('ui.col.path'), primary: true },
  { key: 'modified', label: t('ui.col.modified'), class: 'nowrap', hideMobile: true },
  { key: 'size', label: t('ui.col.size'), num: true },
])
const runCols = computed<Column[]>(() => [
  { key: 'id', label: '#' },
  { key: 'status', label: t('ui.col.status') },
  { key: 'mode', label: t('ui.col.mode') },
  { key: 'trigger', label: t('ui.col.trigger') },
  { key: 'started', label: t('ui.col.started'), class: 'nowrap' },
  { key: 'scanned', label: t('ui.col.scanned'), num: true },
  { key: 'delta', label: t('ui.col.delta'), num: true },
  { key: 'errors', label: t('ui.col.errors'), num: true },
])
</script>

<template>
  <div class="page-head">
    <div>
      <h1>{{ t('ui.nav.stats') }}</h1>
      <p class="sub">{{ t('ui.stats.sub') }}</p>
    </div>
  </div>

  <LoadingBlock v-if="loading" :rows="8" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <template v-else-if="stats && scan">
    <div class="kpis">
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="file" :size="16" /></span>{{ t('ui.stats.fileCount') }}</div>
        <div class="kpi-value">{{ formatNumber(stats.summary.files) }}</div>
        <div class="kpi-sub">{{ t('ui.stats.wholeTarget') }}</div>
      </div>
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="folder" :size="16" /></span>{{ t('ui.stats.dirCount') }}</div>
        <div class="kpi-value">{{ formatNumber(stats.summary.dirs) }}</div>
        <div class="kpi-sub">{{ t('ui.stats.wholeTarget') }}</div>
      </div>
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="hardDrive" :size="16" /></span>{{ t('ui.totalSize') }}</div>
        <div class="kpi-value">{{ formatBytes(stats.summary.size) }}</div>
        <div class="kpi-sub">{{ t('ui.stats.wholeTarget') }}</div>
      </div>
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="clock" :size="16" /></span>{{ t('ui.stats.stale', { count: stats.stale.older_than_days }) }}</div>
        <div class="kpi-value">{{ formatBytes(stats.stale.size) }}</div>
        <div class="kpi-sub">{{ t('common.files', { count: stats.stale.files }) }}</div>
      </div>
    </div>

    <div class="grid-2">
      <section class="card" aria-labelledby="h-type">
        <div class="card-head"><Icon name="chart" :size="16" class="faint" /><h2 id="h-type">{{ t('ui.stats.byType') }}</h2><span class="meta">{{ t('ui.stats.top', { count: stats.by_type.length }) }}</span></div>
        <div class="card-body">
          <EmptyState v-if="!stats.by_type.length" icon="chart" :title="t('ui.stats.noFiles')" />
          <div v-else class="bars">
            <div v-for="x in stats.by_type" :key="x.ext" class="bar-row">
              <span class="bar-label" :title="visible(x.ext)">{{ visible(x.ext) }}</span>
              <div class="bar-track" role="presentation"><div class="bar-fill" :style="{ width: `${Math.max(1, Math.round((x.size / maxType) * 100))}%` }"></div></div>
              <span class="bar-value">{{ formatBytes(x.size) }}<small>{{ t('common.files', { count: x.files }) }}</small></span>
            </div>
          </div>
        </div>
      </section>

      <section class="card" aria-labelledby="h-largest">
        <div class="card-head"><Icon name="file" :size="16" class="faint" /><h2 id="h-largest">{{ t('ui.stats.largest') }}</h2></div>
        <EmptyState v-if="!stats.largest.length" icon="file" :title="t('ui.stats.noFiles')" />
        <DataTable v-else :columns="largestCols" :rows="stats.largest" :row-key="(f) => f.id" :caption="t('ui.stats.largest')">
          <template #cell-path="{ row }"><EntryLink :entry="row" /></template>
          <template #cell-size="{ row }">{{ formatBytes(row.size) }}</template>
        </DataTable>
      </section>
    </div>

    <section class="card" aria-labelledby="h-stale">
      <div class="card-head">
        <Icon name="clock" :size="16" class="faint" /><h2 id="h-stale">{{ t('ui.stats.staleTitle', { count: stats.stale.older_than_days }) }}</h2>
        <span class="meta">{{ t('ui.stats.totalFiles', { count: stats.stale.files }) }}</span>
      </div>
      <EmptyState v-if="!stats.stale.largest.length" icon="clock" :title="t('ui.stats.noStale', { count: stats.stale.older_than_days })" />
      <DataTable v-else :columns="staleCols" :rows="stats.stale.largest" :row-key="(f) => f.id" :caption="t('ui.stats.staleCaption')">
        <template #cell-path="{ row }"><EntryLink :entry="row" /></template>
        <template #cell-modified="{ row }"><span class="mono small">{{ formatTime(row.modified) }}</span></template>
        <template #cell-size="{ row }">{{ formatBytes(row.size) }}</template>
      </DataTable>
    </section>

    <section v-if="suspiciousRun" class="card" aria-labelledby="h-suspicious">
      <div class="card-head"><Icon name="alert" :size="16" class="faint" /><h2 id="h-suspicious">{{ t('ui.stats.suspicious', { run: suspiciousRun.id }) }}</h2></div>
      <div class="card-body stack">
        <div class="alert alert-warning">
          <Icon name="alert" :size="16" />
          <span>{{ t('ui.stats.suspiciousNote', { count: suspiciousRun.pending_deletions ?? 0 }) }}</span>
        </div>
        <div v-for="c in runCommands" :key="c.cmd" class="stack-sm">
          <span class="xs muted">{{ c.text }}</span>
          <CommandBox :command="c.cmd" />
        </div>
      </div>
    </section>

    <section class="card" aria-labelledby="h-runs">
      <div class="card-head">
        <Icon name="refresh" :size="16" class="faint" /><h2 id="h-runs">{{ t('ui.stats.runs') }}</h2>
        <span v-if="lastRun" class="meta">{{ t('ui.stats.lastStarted', { time: formatRelative(lastRun.started) }) }}</span>
      </div>
      <EmptyState v-if="!scan.runs.length" icon="refresh" :title="t('ui.stats.noRunsTitle')" :text="t('ui.stats.noRunsText')" />
      <DataTable v-else :columns="runCols" :rows="scan.runs" :row-key="(r) => r.id" :caption="t('ui.stats.runs')">
        <template #cell-id="{ row }"><span class="mono small">#{{ row.id }}</span></template>
        <template #cell-status="{ row }">
          <StatusChip :label="label(SCAN_STATUS, row.status)" />
          <p v-if="row.notes" class="xs muted prewrap">{{ visibleLines(row.notes) }}</p>
        </template>
        <template #cell-mode="{ row }">{{ label(SCAN_MODE, row.mode).text }}</template>
        <template #cell-trigger="{ row }">{{ label(SCAN_TRIGGER, row.trigger).text }}</template>
        <template #cell-started="{ row }"><span class="mono small">{{ formatTime(row.started) }}</span></template>
        <template #cell-scanned="{ row }">{{ formatNumber(row.scanned) }}</template>
        <template #cell-delta="{ row }">
          <span class="row">
            <span class="chip tone-success" :title="t('ui.stats.added', { value: row.added })">+{{ formatNumber(row.added) }}</span>
            <span class="chip tone-info" :title="t('ui.stats.modified', { value: row.modified })">~{{ formatNumber(row.modified) }}</span>
            <span class="chip tone-accent" :title="t('ui.stats.moved', { value: row.moved })">→{{ formatNumber(row.moved) }}</span>
            <span class="chip tone-danger" :title="t('ui.stats.deleted', { value: row.deleted })">−{{ formatNumber(row.deleted) }}</span>
            <span v-if="row.pending_deletions" class="chip tone-warning">{{ t('ui.stats.pendingDeletions', { count: row.pending_deletions }) }}</span>
          </span>
        </template>
        <template #cell-errors="{ row }"><span :class="row.errors ? 'strong' : 'muted'">{{ formatNumber(row.errors) }}</span></template>
      </DataTable>
    </section>

    <section v-if="scan.latest_errors.length" class="card" aria-labelledby="h-errs">
      <div class="card-head"><Icon name="alert" :size="16" class="faint" /><h2 id="h-errs">{{ t('ui.stats.latestErrors') }}</h2><span class="meta">{{ t('ui.stats.errorCount', { count: scan.latest_errors.length }) }}</span></div>
      <ul class="file-list">
        <li v-for="(e, i) in scan.latest_errors" :key="i" class="stack-sm">
          <div class="row">
            <span class="chip tone-danger">{{ e.type }}</span>
            <span class="path"><NameText v-if="e.path" :text="e.path" /><template v-else>{{ t('ui.stats.gone') }}</template></span>
          </div>
          <p v-if="e.message" class="xs muted prewrap">{{ visible(e.message, true) }}</p>
        </li>
      </ul>
    </section>
  </template>
</template>
