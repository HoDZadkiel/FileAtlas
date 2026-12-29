<script setup lang="ts">
import { t } from '@/i18n'
import { visible } from '@/utils/visible'
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { api, targetPath } from '@/api/client'
import type { TreeResponse } from '@/api/types'
import Breadcrumb from '@/components/Breadcrumb.vue'
import DataTable, { type Column } from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import EntryLink from '@/components/EntryLink.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import { useLoader } from '@/composables/useLoader'
import { useSession } from '@/composables/useSession'
import { formatBytes, formatNumber, formatTime, parentPath } from '@/utils/format'

const route = useRoute()
const { state } = useSession()
const target = state.target as string
const path = computed(() => (typeof route.query.path === 'string' ? route.query.path : ''))

const { data, error, missing, loading, reload } = useLoader(path, () =>
  api.get<TreeResponse>(targetPath(target, '/tree'), { path: path.value }),
)

const node = computed(() => data.value?.tree ?? null)
const kids = computed(() => node.value?.children ?? [])
const maxSize = computed(() => Math.max(1, ...kids.value.map((k) => k.size ?? 0)))

const columns = computed<Column[]>(() => [
  { key: 'name', label: t('ui.col.name'), primary: true },
  { key: 'size', label: t('ui.col.size'), num: true },
  { key: 'share', label: t('ui.col.share'), class: 'hide-mobile' },
  { key: 'modified', label: t('ui.col.modified'), class: 'nowrap' },
  { key: 'content', label: t('ui.col.content'), num: true },
])
</script>

<template>
  <div class="page-head">
    <div class="grow stack-sm">
      <Breadcrumb :root="target" :path="path" />
      <h1 class="entry-title">{{ visible(path.split('/').pop() || target) }}</h1>
    </div>
  </div>

  <LoadingBlock v-if="loading" />
  <ErrorState v-else-if="error" :message="error" :missing="missing" @retry="reload">
    <RouterLink class="btn btn-secondary btn-sm" :to="{ name: 'browse' }"><Icon name="chevronLeft" :size="14" />{{ t('ui.browse.toRoot') }}</RouterLink>
  </ErrorState>
  <template v-else-if="node">
    <div class="kpis">
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="file" :size="16" /></span>{{ t('ui.browse.files') }}</div>
        <div class="kpi-value">{{ formatNumber(node.files) }}</div>
        <div class="kpi-sub">{{ t('ui.browse.withSubfolders') }}</div>
      </div>
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="folder" :size="16" /></span>{{ t('ui.browse.dirs') }}</div>
        <div class="kpi-value">{{ formatNumber(node.dirs) }}</div>
        <div class="kpi-sub">{{ t('ui.browse.withSubfolders') }}</div>
      </div>
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="hardDrive" :size="16" /></span>{{ t('ui.totalSize') }}</div>
        <div class="kpi-value">{{ formatBytes(node.size) }}</div>
        <div class="kpi-sub">{{ t('ui.browse.folderModified', { time: formatTime(node.modified) }) }}</div>
      </div>
    </div>

    <div class="card">
      <EmptyState v-if="!kids.length" icon="folder" :title="t('ui.browse.emptyTitle')" :text="path ? t('ui.browse.emptySub') : t('ui.browse.emptyRoot')">
        <div v-if="path" class="row">
          <RouterLink class="btn btn-secondary btn-sm" :to="{ name: 'browse', query: parentPath(path) ? { path: parentPath(path) } : {} }"><Icon name="chevronLeft" :size="14" />{{ t('ui.browse.up') }}</RouterLink>
          <RouterLink class="btn btn-ghost btn-sm" :to="{ name: 'search' }"><Icon name="search" :size="14" />{{ t('ui.nav.search') }}</RouterLink>
        </div>
      </EmptyState>
      <DataTable v-else :columns="columns" :rows="kids" :row-key="(k) => k.id" :caption="t('ui.browse.caption')">
        <template #cell-name="{ row }"><EntryLink :entry="row" show="name" /></template>
        <template #cell-size="{ row }">{{ formatBytes(row.size) }}</template>
        <template #cell-share="{ row }">
          <div class="bar-track inline" :title="`${Math.round(((row.size ?? 0) / (node.size || 1)) * 100)}%`">
            <div class="bar-fill" :style="{ width: `${Math.max(1, Math.round(((row.size ?? 0) / maxSize) * 100))}%` }"></div>
          </div>
        </template>
        <template #cell-modified="{ row }"><span class="mono small">{{ formatTime(row.modified) }}</span></template>
        <template #cell-content="{ row }">
          <span v-if="row.kind === 'dir'" class="muted">{{ t('ui.browse.contents', { files: t('common.files', { count: row.files ?? 0 }), dirs: t('common.dirs', { count: row.dirs ?? 0 }) }) }}</span>
          <span v-else class="tag">{{ visible(row.ext || '—') }}</span>
        </template>
      </DataTable>
      <div v-if="node.more" class="card-foot row">
        <Icon name="info" :size="15" />
        <span>{{ t('ui.browse.more', { count: node.more.count, size: formatBytes(node.more.size) }) }}</span>
        <RouterLink :to="{ name: 'search', query: path ? { path } : {} }">{{ t('ui.browse.searchHere') }}</RouterLink>
      </div>
    </div>
  </template>
</template>
