<script setup lang="ts">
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

const columns: Column[] = [
  { key: 'name', label: '名稱', primary: true },
  { key: 'size', label: '大小', num: true },
  { key: 'share', label: '占比', class: 'hide-mobile' },
  { key: 'modified', label: '修改時間', class: 'nowrap' },
  { key: 'content', label: '內容', num: true },
]
</script>

<template>
  <div class="page-head">
    <div class="grow stack-sm">
      <Breadcrumb :root="target" :path="path" />
      <h1 class="entry-title">{{ path.split('/').pop() || target }}</h1>
    </div>
  </div>

  <LoadingBlock v-if="loading" />
  <ErrorState v-else-if="error" :message="error" :missing="missing" @retry="reload">
    <RouterLink class="btn btn-secondary btn-sm" :to="{ name: 'browse' }"><Icon name="chevronLeft" :size="14" />回到最上層</RouterLink>
  </ErrorState>
  <template v-else-if="node">
    <div class="kpis">
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="file" :size="16" /></span>檔案</div>
        <div class="kpi-value">{{ formatNumber(node.files) }}</div>
        <div class="kpi-sub">含子資料夾</div>
      </div>
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="folder" :size="16" /></span>資料夾</div>
        <div class="kpi-value">{{ formatNumber(node.dirs) }}</div>
        <div class="kpi-sub">含子資料夾</div>
      </div>
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="hardDrive" :size="16" /></span>總容量</div>
        <div class="kpi-value">{{ formatBytes(node.size) }}</div>
        <div class="kpi-sub">資料夾最後修改 {{ formatTime(node.modified) }}</div>
      </div>
    </div>

    <div class="card">
      <EmptyState v-if="!kids.length" icon="folder" title="這個資料夾是空的" :text="path ? '回上一層，或用搜尋找其他位置的檔案。' : '這個 target 還沒有掃描到任何項目；掃描由主機上的排程或 CLI 觸發。'">
        <div v-if="path" class="row">
          <RouterLink class="btn btn-secondary btn-sm" :to="{ name: 'browse', query: parentPath(path) ? { path: parentPath(path) } : {} }"><Icon name="chevronLeft" :size="14" />回上一層</RouterLink>
          <RouterLink class="btn btn-ghost btn-sm" :to="{ name: 'search' }"><Icon name="search" :size="14" />搜尋</RouterLink>
        </div>
      </EmptyState>
      <DataTable v-else :columns="columns" :rows="kids" :row-key="(k) => k.id" caption="這一層的項目">
        <template #cell-name="{ row }"><EntryLink :entry="row" show="name" /></template>
        <template #cell-size="{ row }">{{ formatBytes(row.size) }}</template>
        <template #cell-share="{ row }">
          <div class="bar-track inline" :title="`${Math.round(((row.size ?? 0) / (node.size || 1)) * 100)}%`">
            <div class="bar-fill" :style="{ width: `${Math.max(1, Math.round(((row.size ?? 0) / maxSize) * 100))}%` }"></div>
          </div>
        </template>
        <template #cell-modified="{ row }"><span class="mono small">{{ formatTime(row.modified) }}</span></template>
        <template #cell-content="{ row }">
          <span v-if="row.kind === 'dir'" class="muted">{{ formatNumber(row.files) }} 檔／{{ formatNumber(row.dirs) }} 夾</span>
          <span v-else class="tag">{{ row.ext || '—' }}</span>
        </template>
      </DataTable>
      <div v-if="node.more" class="card-foot row">
        <Icon name="info" :size="15" />
        <span>另有 {{ formatNumber(node.more.count) }} 項（{{ formatBytes(node.more.size) }}）未列出：每層最多顯示 200 項，資料夾在前、依大小排序。</span>
        <RouterLink :to="{ name: 'search', query: path ? { path } : {} }">用搜尋找這個資料夾內的檔案 →</RouterLink>
      </div>
    </div>
  </template>
</template>
