<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { api, targetPath } from '@/api/client'
import type { FileResponse } from '@/api/types'
import Breadcrumb from '@/components/Breadcrumb.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import { useSession } from '@/composables/useSession'
import { formatBytes, formatNumber, formatTime, parentPath } from '@/utils/format'
import { changeLabel, FEATURE_FIELD, FEATURE_GROUP, featureValue } from '@/utils/labels'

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
    const items = Object.entries(values).map(([k, v]) => [FEATURE_FIELD[k] ?? k, featureValue(v)] as [string, string])
    if (items.length) out.push({ group: FEATURE_GROUP[group] ?? group, items })
  }
  return out
})
</script>

<template>
  <LoadingBlock v-if="loading" :rows="8" />
  <ErrorState v-else-if="error" :message="error" :missing="missing" heading @retry="reload">
    <RouterLink class="btn btn-secondary btn-sm" :to="{ name: 'browse' }"><Icon name="chevronLeft" :size="14" />回到瀏覽</RouterLink>
  </ErrorState>
  <template v-else-if="e">
    <div class="stack-sm">
      <Breadcrumb :root="target" :path="parent" />
      <div class="page-head">
        <div class="row grow">
          <Icon :name="e.kind === 'dir' ? 'folder' : 'file'" :size="22" class="faint" />
          <h1 class="entry-title">{{ e.name }}</h1>
          <span v-if="e.is_sensitive" class="chip chip-lg tone-danger"><Icon name="lock" :size="13" />敏感檔</span>
          <span v-if="e.is_placeholder" class="chip chip-lg tone-info"><Icon name="cloud" :size="13" />雲端佔位檔</span>
          <span v-if="e.needs_recheck" class="chip chip-lg tone-warning"><Icon name="refresh" :size="13" />待重新檢查</span>
        </div>
        <div class="page-head-actions">
          <RouterLink class="btn btn-secondary" :to="{ name: 'browse', query: parent ? { path: parent } : {} }">
            <Icon name="chevronLeft" :size="15" />返回資料夾
          </RouterLink>
        </div>
      </div>
    </div>

    <div v-if="e.is_sensitive" class="alert alert-danger">
      <Icon name="lock" :size="16" />
      <span>敏感檔只記錄存在：不計算 hash、不擷取任何內容特徵，也不能成為 Plan 的操作對象。</span>
    </div>

    <div class="grid-main-side">
      <section class="card" aria-labelledby="h-basic">
        <div class="card-head"><Icon name="info" :size="16" class="faint" /><h2 id="h-basic">基本資料</h2></div>
        <div class="card-body">
          <dl class="dl">
            <dt>路徑</dt><dd class="path">{{ e.path }}</dd>
            <dt>大小</dt><dd>{{ formatBytes(e.size) }} <span class="muted small">（{{ formatNumber(e.size) }} bytes）</span></dd>
            <dt>修改時間</dt><dd class="mono small">{{ formatTime(e.modified) }}</dd>
            <template v-if="e.created"><dt>建立時間</dt><dd class="mono small">{{ formatTime(e.created) }}</dd></template>
            <template v-if="e.kind === 'file'"><dt>MIME</dt><dd class="mono small">{{ e.mime || '—' }}</dd></template>
            <template v-if="e.owner"><dt>擁有者</dt><dd>{{ e.owner }}</dd></template>
            <template v-if="e.kind === 'file'">
              <dt>內容 hash</dt>
              <dd v-if="e.is_sensitive" class="muted">不擷取（敏感檔只記錄存在）</dd>
              <dd v-else-if="e.hash?.xxh3_128" class="mono small">
                xxh3 {{ e.hash.xxh3_128 }}
                <span v-if="e.hash.partial" class="chip tone-warning" title="大檔只讀取頭、中、尾計算">部分</span>
              </dd>
              <dd v-else class="muted">—</dd>
              <template v-if="e.hash?.sha256"><dt>SHA-256</dt><dd class="mono small">{{ e.hash.sha256 }}</dd></template>
            </template>
          </dl>
        </div>
      </section>

      <div class="stack">
        <section class="card" aria-labelledby="h-tags">
          <div class="card-head"><Icon name="tag" :size="16" class="faint" /><h2 id="h-tags">標籤</h2></div>
          <div class="card-body">
            <div v-if="e.tags?.length" class="row"><span v-for="t in e.tags" :key="t" class="tag">{{ t }}</span></div>
            <p v-else class="small muted">沒有標籤</p>
            <p v-if="masked" class="xs muted">masked：只顯示依副檔名產生的標籤。</p>
          </div>
        </section>

        <section class="card" aria-labelledby="h-hist">
          <div class="card-head"><Icon name="history" :size="16" class="faint" /><h2 id="h-hist">近期變更</h2></div>
          <div class="card-body">
            <ol v-if="e.recent_changes.length" class="timeline">
              <li v-for="(c, i) in e.recent_changes" :key="i">
                <StatusChip :label="changeLabel(c)" />
                <span class="mono xs muted">{{ formatTime(c.at) }}</span>
                <span v-if="c.change === 'moved' && c.from" class="path xs">{{ c.from }}<span class="arrow">→</span>{{ c.to }}</span>
              </li>
            </ol>
            <p v-else class="small muted">沒有紀錄</p>
          </div>
        </section>
      </div>
    </div>

    <section v-if="e.kind === 'file'" class="card" aria-labelledby="h-feat">
      <div class="card-head"><Icon name="sparkle" :size="16" class="faint" /><h2 id="h-feat">擷取特徵</h2></div>
      <div class="card-body stack">
        <div v-if="masked" class="alert alert-warning"><Icon name="eyeOff" :size="16" /><span>masked：標題、作者、摘要等欄位不顯示。</span></div>
        <EmptyState v-if="!features.length" icon="sparkle" :title="e.is_sensitive ? '敏感檔不擷取任何內容特徵' : '沒有擷取到特徵'" />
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
      <span>網頁不提供檔案內容、預覽或下載；要處理檔案請透過 Plan，並在主機的 CLI 核准。</span>
    </div>
  </template>
  <EmptyState v-else title="找不到這個檔案" />
</template>
