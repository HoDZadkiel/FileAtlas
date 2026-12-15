<script setup lang="ts">
import { ref } from 'vue'
import { api, targetPath } from '@/api/client'
import type { DupGroup, DupsResponse } from '@/api/types'
import EmptyState from '@/components/EmptyState.vue'
import EntryLink from '@/components/EntryLink.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import Pager from '@/components/Pager.vue'
import { useCursorList, useLoader } from '@/composables/useLoader'
import { useSession } from '@/composables/useSession'
import { formatBytes, formatNumber, formatTime } from '@/utils/format'

const { state } = useSession()
const target = state.target as string
const summary = ref<{ groups: number; wasted: number } | null>(null)
const list = useCursorList<DupGroup>((cursor) => api.get<DupsResponse>(targetPath(target, '/duplicates'), { cursor }))

const { error, loading, reload } = useLoader(
  () => target,
  async () => {
    const res = await api.get<DupsResponse>(targetPath(target, '/duplicates'))
    summary.value = { groups: res.total_groups, wasted: res.total_wasted }
    list.reset(res)
    return res
  },
)
</script>

<template>
  <div class="page-head">
    <div>
      <h1>重複檔</h1>
      <p class="sub">依內容 hash 分組，最浪費空間的群組在前。</p>
    </div>
  </div>

  <LoadingBlock v-if="loading" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <template v-else>
    <div v-if="summary && summary.groups" class="kpis">
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="layers" :size="16" /></span>重複群組</div>
        <div class="kpi-value">{{ formatNumber(summary.groups) }}</div>
      </div>
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="hardDrive" :size="16" /></span>可省下的空間</div>
        <div class="kpi-value">{{ formatBytes(summary.wasted) }}</div>
        <div class="kpi-sub">每組保留一份時</div>
      </div>
    </div>

    <div v-if="!list.items.value.length" class="card">
      <EmptyState icon="layers" title="沒有重複檔" text="目前沒有內容 hash 相同的檔案。" />
    </div>

    <section v-for="(g, i) in list.items.value" :key="i" class="card" :aria-label="`重複群組 ${i + 1}`">
      <div class="dup-head">
        <div class="dup-stat"><span class="k">浪費</span><span class="v">{{ formatBytes(g.wasted) }}</span></div>
        <div class="dup-stat"><span class="k">單檔大小</span><span class="v">{{ formatBytes(g.size) }}</span></div>
        <div class="dup-stat"><span class="k">份數</span><span class="v">{{ formatNumber(g.copies) }}</span></div>
        <span v-if="g.confidence !== 'exact'" class="chip tone-warning" title="大檔只比對頭、中、尾，不能當成確定重複"><Icon name="alert" :size="13" />hash 為部分比對</span>
        <span v-else class="chip tone-success"><Icon name="check" :size="13" />完整比對</span>
      </div>
      <ul class="file-list">
        <li v-for="f in g.files" :key="f.id">
          <span class="grow"><EntryLink :entry="f" /></span>
          <span class="mono xs muted nowrap hide-mobile">{{ formatTime(f.modified) }}</span>
        </li>
        <li v-if="g.copies > g.files.length" class="xs muted">另有 {{ formatNumber(g.copies - g.files.length) }} 份未列出</li>
      </ul>
    </section>

    <p v-if="list.moreError.value" class="alert alert-danger" role="alert">{{ list.moreError.value }}</p>
    <Pager :loading="list.loadingMore.value" :has-more="!!list.cursor.value" @more="list.more" />
  </template>
</template>
