<script setup lang="ts">
import { t } from '@/i18n'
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
      <h1>{{ t('ui.nav.dups') }}</h1>
      <p class="sub">{{ t('ui.dups.sub') }}</p>
    </div>
  </div>

  <LoadingBlock v-if="loading" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <template v-else>
    <div v-if="summary && summary.groups" class="kpis">
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="layers" :size="16" /></span>{{ t('ui.dups.groups') }}</div>
        <div class="kpi-value">{{ formatNumber(summary.groups) }}</div>
      </div>
      <div class="card kpi">
        <div class="kpi-top"><span class="kpi-icon"><Icon name="hardDrive" :size="16" /></span>{{ t('ui.dups.savable') }}</div>
        <div class="kpi-value">{{ formatBytes(summary.wasted) }}</div>
        <div class="kpi-sub">{{ t('ui.dups.keepOne') }}</div>
      </div>
    </div>

    <div v-if="!list.items.value.length" class="card">
      <EmptyState icon="layers" :title="t('ui.dups.emptyTitle')" :text="t('ui.dups.emptyText')" />
    </div>

    <section v-for="(g, i) in list.items.value" :key="i" class="card" :aria-label="t('ui.dups.group', { index: i + 1 })">
      <div class="dup-head">
        <div class="dup-stat"><span class="k">{{ t('ui.dups.wasted') }}</span><span class="v">{{ formatBytes(g.wasted) }}</span></div>
        <div class="dup-stat"><span class="k">{{ t('ui.dups.fileSize') }}</span><span class="v">{{ formatBytes(g.size) }}</span></div>
        <div class="dup-stat"><span class="k">{{ t('ui.dups.copies') }}</span><span class="v">{{ formatNumber(g.copies) }}</span></div>
        <span v-if="g.confidence !== 'exact'" class="chip tone-warning" :title="t('ui.dups.partialHint')"><Icon name="alert" :size="13" />{{ t('ui.dups.partial') }}</span>
        <span v-else class="chip tone-success"><Icon name="check" :size="13" />{{ t('ui.dups.exact') }}</span>
      </div>
      <ul class="file-list">
        <li v-for="f in g.files" :key="f.id">
          <span class="grow"><EntryLink :entry="f" /></span>
          <span class="mono xs muted nowrap hide-mobile">{{ formatTime(f.modified) }}</span>
        </li>
        <li v-if="g.copies > g.files.length" class="xs muted">{{ t('ui.dups.moreCopies', { count: g.copies - g.files.length }) }}</li>
      </ul>
    </section>

    <p v-if="list.moreError.value" class="alert alert-danger" role="alert">{{ list.moreError.value }}</p>
    <Pager :loading="list.loadingMore.value" :has-more="!!list.cursor.value" @more="list.more" />
  </template>
</template>
