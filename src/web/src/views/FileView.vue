<script setup lang="ts">
import { t } from '@/i18n'
import { visible, visibleLines } from '@/utils/visible'
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { api, targetPath } from '@/api/client'
import type { FileResponse } from '@/api/types'
import Breadcrumb from '@/components/Breadcrumb.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import NameText from '@/components/NameText.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import { useSession } from '@/composables/useSession'
import { formatBytes, formatTime, parentPath } from '@/utils/format'
import { changeLabel, featureField, featureGroup, featureValue } from '@/utils/labels'

const route = useRoute()
const { state, masked } = useSession()
const target = state.target as string
const id = computed(() => String(route.query.id ?? ''))

const { data, error, missing, loading, reload } = useLoader(id, () =>
  api.get<FileResponse>(targetPath(target, '/file'), { id: id.value }),
)
const e = computed(() => data.value?.entry ?? null)
const parent = computed(() => (e.value ? parentPath(e.value.path) : ''))

const features = computed(() => {
  const out: { group: string; items: [string, string][] }[] = []
  for (const [group, values] of Object.entries(e.value?.features ?? {})) {
    if (!values || group === 'hash' || group === 'mime') continue
    const items = Object.entries(values).map(([k, v]) => [featureField(k), visibleLines(featureValue(v))] as [string, string])
    if (items.length) out.push({ group: featureGroup(group), items })
  }
  return out
})
</script>

<template>
  <LoadingBlock v-if="loading" :rows="8" />
  <ErrorState v-else-if="error" :message="error" :missing="missing" heading @retry="reload">
    <RouterLink class="btn btn-secondary btn-sm" :to="{ name: 'browse' }"><Icon name="chevronLeft" :size="14" />{{ t('ui.file.backToBrowse') }}</RouterLink>
  </ErrorState>
  <template v-else-if="e">
    <div class="stack-sm">
      <Breadcrumb :root="target" :path="parent" />
      <div class="page-head">
        <div class="row grow">
          <Icon :name="e.kind === 'dir' ? 'folder' : 'file'" :size="22" class="faint" />
          <h1 class="entry-title"><NameText :text="e.name" /></h1>
          <span v-if="e.is_sensitive" class="chip chip-lg tone-danger"><Icon name="lock" :size="13" />{{ t('ui.file.sensitive') }}</span>
          <span v-if="e.is_placeholder" class="chip chip-lg tone-info"><Icon name="cloud" :size="13" />{{ t('ui.file.placeholder') }}</span>
          <span v-if="e.needs_recheck" class="chip chip-lg tone-warning"><Icon name="refresh" :size="13" />{{ t('ui.file.recheck') }}</span>
        </div>
        <div class="page-head-actions">
          <RouterLink class="btn btn-secondary" :to="{ name: 'browse', query: parent ? { path: parent } : {} }">
            <Icon name="chevronLeft" :size="15" />{{ t('ui.file.backToFolder') }}
          </RouterLink>
        </div>
      </div>
    </div>

    <div v-if="e.is_sensitive" class="alert alert-danger">
      <Icon name="lock" :size="16" />
      <span>{{ t('ui.file.sensitiveNote') }}</span>
    </div>

    <div class="grid-main-side">
      <section class="card" aria-labelledby="h-basic">
        <div class="card-head"><Icon name="info" :size="16" class="faint" /><h2 id="h-basic">{{ t('ui.file.basic') }}</h2></div>
        <div class="card-body">
          <dl class="dl">
            <dt>{{ t('ui.col.path') }}</dt><dd class="path"><NameText :text="e.path" /></dd>
            <dt>{{ t('ui.col.size') }}</dt><dd>{{ formatBytes(e.size) }} <span class="muted small">{{ t('ui.file.bytes', { count: e.size ?? 0 }) }}</span></dd>
            <dt>{{ t('ui.col.modified') }}</dt><dd class="mono small">{{ formatTime(e.modified) }}</dd>
            <template v-if="e.created"><dt>{{ t('ui.file.created') }}</dt><dd class="mono small">{{ formatTime(e.created) }}</dd></template>
            <template v-if="e.kind === 'file'"><dt>MIME</dt><dd class="mono small">{{ e.mime || '—' }}</dd></template>
            <template v-if="e.owner"><dt>{{ t('ui.file.owner') }}</dt><dd>{{ visible(e.owner) }}</dd></template>
            <template v-if="e.kind === 'file'">
              <dt>{{ t('ui.file.hash') }}</dt>
              <dd v-if="e.is_sensitive" class="muted">{{ t('ui.file.hashSkipped') }}</dd>
              <dd v-else-if="e.hash?.xxh3_128" class="mono small">
                xxh3 {{ e.hash.xxh3_128 }}
                <span v-if="e.hash.partial" class="chip tone-warning" :title="t('ui.file.partialHint')">{{ t('ui.file.partial') }}</span>
              </dd>
              <dd v-else class="muted">—</dd>
              <template v-if="e.hash?.sha256"><dt>SHA-256</dt><dd class="mono small">{{ e.hash.sha256 }}</dd></template>
            </template>
          </dl>
        </div>
      </section>

      <div class="stack">
        <section class="card" aria-labelledby="h-tags">
          <div class="card-head"><Icon name="tag" :size="16" class="faint" /><h2 id="h-tags">{{ t('ui.file.tags') }}</h2></div>
          <div class="card-body">
            <div v-if="e.tags?.length" class="row"><span v-for="tag in e.tags" :key="tag" class="tag">{{ visible(tag) }}</span></div>
            <p v-else class="small muted">{{ t('ui.file.noTags') }}</p>
            <p v-if="masked" class="xs muted">{{ t('ui.file.maskedTags') }}</p>
          </div>
        </section>

        <section class="card" aria-labelledby="h-hist">
          <div class="card-head"><Icon name="history" :size="16" class="faint" /><h2 id="h-hist">{{ t('ui.file.recent') }}</h2></div>
          <div class="card-body">
            <ol v-if="e.recent_changes.length" class="timeline">
              <li v-for="(c, i) in e.recent_changes" :key="i">
                <StatusChip :label="changeLabel(c)" />
                <span class="mono xs muted">{{ formatTime(c.at) }}</span>
                <span v-if="c.change === 'moved' && c.from" class="path xs"><NameText :text="c.from" /><span class="arrow">→</span><NameText :text="c.to ?? '—'" /></span>
              </li>
            </ol>
            <p v-else class="small muted">{{ t('ui.file.noRecords') }}</p>
          </div>
        </section>
      </div>
    </div>

    <section v-if="e.kind === 'file'" class="card" aria-labelledby="h-feat">
      <div class="card-head"><Icon name="sparkle" :size="16" class="faint" /><h2 id="h-feat">{{ t('ui.file.features') }}</h2></div>
      <div class="card-body stack">
        <div v-if="masked" class="alert alert-warning"><Icon name="eyeOff" :size="16" /><span>{{ t('ui.file.maskedFeatures') }}</span></div>
        <EmptyState v-if="!features.length" icon="sparkle" :title="e.is_sensitive ? t('ui.file.sensitiveNoFeatures') : t('ui.file.noFeatures')" />
        <div v-else class="grid-2">
          <div v-for="g in features" :key="g.group" class="stack-sm">
            <h3 class="small muted">{{ g.group }}</h3>
            <dl class="dl"><template v-for="[k, v] in g.items" :key="k"><dt>{{ k }}</dt><dd class="small">{{ v }}</dd></template></dl>
          </div>
        </div>
      </div>
    </section>

    <div class="alert alert-neutral">
      <Icon name="shield" :size="16" />
      <span>{{ t('ui.file.noContent') }}</span>
    </div>
  </template>
  <EmptyState v-else :title="t('ui.file.notFound')" />
</template>
