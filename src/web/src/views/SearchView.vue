<script setup lang="ts">
import { t } from '@/i18n'
import { visible } from '@/utils/visible'
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, targetPath } from '@/api/client'
import type { EntryView, FilesResponse } from '@/api/types'
import DataTable, { type Column } from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import EntryLink from '@/components/EntryLink.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import Pager from '@/components/Pager.vue'
import { useCursorList } from '@/composables/useLoader'
import { useSession } from '@/composables/useSession'
import { dateInputToIso, formatBytes, formatTime } from '@/utils/format'

const route = useRoute()
const router = useRouter()
const { state, masked } = useSession()
const target = state.target as string
const textSearch = computed(() => state.targets.find((x) => x.name === target)?.text_search ?? false)

const UNITS = [
  { v: 1, t: 'B' },
  { v: 1024, t: 'KB' },
  { v: 1024 ** 2, t: 'MB' },
  { v: 1024 ** 3, t: 'GB' },
]
const TEXT_KEYS = ['name_contains', 'text', 'ext', 'tag', 'path', 'modified_after', 'modified_before'] as const
const q = (k: string) => (typeof route.query[k] === 'string' ? (route.query[k] as string) : '')

function splitBytes(raw: string): { n: string; unit: number } {
  const b = Number(raw)
  if (!raw || !Number.isFinite(b)) return { n: '', unit: 1024 ** 2 }
  const u = [...UNITS].reverse().find((x) => b >= x.v && b % x.v === 0) ?? UNITS[0]!
  return { n: String(b / u.v), unit: u.v }
}

const form = reactive<Record<string, string>>(Object.fromEntries(TEXT_KEYS.map((k) => [k, q(k)])))
const minSize = reactive(splitBytes(q('min_size')))
const maxSize = reactive(splitBytes(q('max_size')))

const sortOptions = computed(() =>
  [
    { v: 'path', t: t('ui.col.path') },
    { v: 'name', t: t('ui.col.name') },
    { v: 'size', t: t('ui.col.size') },
    { v: 'modified', t: t('ui.col.modified') },
  ].filter((o) => !(masked.value && (o.v === 'path' || o.v === 'name'))),
)
const sort = ref(q('sort') || (masked.value ? 'size' : 'path'))
const order = ref(q('order') || (sort.value === 'size' || sort.value === 'modified' ? 'desc' : 'asc'))
watch(sort, (s, old) => {
  if (old && !q('order')) order.value = s === 'size' || s === 'modified' ? 'desc' : 'asc'
})

const advancedKeys = ['text', 'ext', 'tag', 'path', 'modified_after', 'modified_before', 'min_size', 'max_size']
const showAdvanced = ref(advancedKeys.some((k) => q(k)))
const activeFilters = computed(() => advancedKeys.filter((k) => q(k)).length)

function toBytes(s: { n: string; unit: number }): string | undefined {
  if (s.n === '') return undefined
  const v = Number(s.n)
  return Number.isFinite(v) && v >= 0 ? String(Math.round(v * s.unit)) : undefined
}

function submit(): void {
  const query: Record<string, string> = { run: '1', sort: sort.value, order: order.value }
  for (const k of TEXT_KEYS) {
    if ((masked.value && k === 'name_contains') || (!textSearch.value && k === 'text')) continue
    if (form[k]) query[k] = form[k]
  }
  const mn = toBytes(minSize)
  const mx = toBytes(maxSize)
  if (mn) query.min_size = mn
  if (mx) query.max_size = mx
  router.push({ name: 'search', query })
}

function reset(): void {
  router.push({ name: 'search' })
}

// ---- 結果 ----
const ran = computed(() => q('run') === '1')
const params = computed(() => {
  const p: Record<string, string | number> = { sort: sort.value, order: order.value, limit: 50 }
  for (const k of ['name_contains', 'text', 'ext', 'tag', 'path', 'min_size', 'max_size']) if (q(k)) p[k] = q(k)
  for (const k of ['modified_after', 'modified_before']) {
    const iso = dateInputToIso(q(k))
    if (iso) p[k] = iso
  }
  return p
})

const total = ref<number | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const list = useCursorList<EntryView>((cursor) =>
  api.get<FilesResponse>(targetPath(target, '/files'), { ...params.value, cursor }),
)

async function runSearch(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    const res = await api.get<FilesResponse>(targetPath(target, '/files'), params.value)
    total.value = res.total
    list.reset(res)
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    loading.value = false
  }
}
if (ran.value) runSearch()

const columns = computed<Column[]>(() => [
  { key: 'path', label: t('ui.col.path'), primary: true },
  { key: 'size', label: t('ui.col.size'), num: true },
  { key: 'modified', label: t('ui.col.modified'), class: 'nowrap' },
  { key: 'type', label: t('ui.col.type') },
])
</script>

<template>
  <div class="page-head">
    <div>
      <h1>{{ t('ui.nav.search') }}</h1>
      <p class="sub">{{ t('ui.search.sub') }}</p>
    </div>
  </div>

  <form class="card" role="search" @submit.prevent="submit">
    <div class="card-body stack">
      <div class="row nowrap-row">
        <div class="input-icon grow">
          <Icon name="search" :size="17" />
          <label class="sr-only" for="q-name_contains">{{ t('ui.search.name') }}</label>
          <input
            id="q-name_contains"
            v-model="form.name_contains"
            class="input"
            type="search"
            :disabled="masked"
            :placeholder="masked ? t('ui.search.nameMasked') : t('ui.search.namePlaceholder')"
          />
        </div>
        <button type="button" class="btn btn-secondary" :aria-expanded="showAdvanced" aria-controls="adv" @click="showAdvanced = !showAdvanced">
          <Icon name="filter" :size="15" />{{ t('ui.search.filters') }}<span v-if="activeFilters" class="chip tone-accent">{{ activeFilters }}</span>
        </button>
        <button class="btn" type="submit"><Icon name="search" :size="15" />{{ t('ui.nav.search') }}</button>
      </div>

      <div v-show="showAdvanced" id="adv" class="stack">
        <hr class="divider" />
        <div class="form-grid">
          <div class="field">
            <label for="q-text">{{ t('ui.search.text') }}</label>
            <input id="q-text" v-model="form.text" class="input" type="text" :disabled="!textSearch" :placeholder="masked ? t('ui.search.textMasked') : textSearch ? t('ui.search.textPlaceholder') : t('ui.search.textOff')" />
          </div>
          <div class="field">
            <label for="q-ext">{{ t('ui.search.ext') }}</label>
            <input id="q-ext" v-model="form.ext" class="input" type="text" :placeholder="t('ui.search.extPlaceholder')" />
          </div>
          <div class="field">
            <label for="q-tag">{{ t('ui.search.tag') }}</label>
            <input id="q-tag" v-model="form.tag" class="input" type="text" :placeholder="t('ui.search.tagPlaceholder')" />
          </div>
          <div class="field">
            <label for="q-path">{{ t('ui.search.path') }}</label>
            <input id="q-path" v-model="form.path" class="input" type="text" :placeholder="t('ui.search.pathPlaceholder')" />
          </div>
          <div class="field">
            <label for="q-min">{{ t('ui.search.minSize') }}</label>
            <div class="row nowrap-row">
              <input id="q-min" v-model="minSize.n" class="input" type="number" min="0" step="any" inputmode="decimal" />
              <select v-model.number="minSize.unit" class="select" :aria-label="t('ui.search.minUnit')"><option v-for="u in UNITS" :key="u.t" :value="u.v">{{ u.t }}</option></select>
            </div>
          </div>
          <div class="field">
            <label for="q-max">{{ t('ui.search.maxSize') }}</label>
            <div class="row nowrap-row">
              <input id="q-max" v-model="maxSize.n" class="input" type="number" min="0" step="any" inputmode="decimal" />
              <select v-model.number="maxSize.unit" class="select" :aria-label="t('ui.search.maxUnit')"><option v-for="u in UNITS" :key="u.t" :value="u.v">{{ u.t }}</option></select>
            </div>
          </div>
          <div class="field">
            <label for="q-after">{{ t('ui.search.after') }}</label>
            <input id="q-after" v-model="form.modified_after" class="input" type="date" />
          </div>
          <div class="field">
            <label for="q-before">{{ t('ui.search.before') }}</label>
            <input id="q-before" v-model="form.modified_before" class="input" type="date" />
          </div>
          <div class="field">
            <label for="q-sort">{{ t('ui.search.sort') }}</label>
            <select id="q-sort" v-model="sort" class="select">
              <option v-for="o in sortOptions" :key="o.v" :value="o.v">{{ o.t }}</option>
            </select>
          </div>
          <div class="field">
            <label for="q-order">{{ t('ui.search.order') }}</label>
            <select id="q-order" v-model="order" class="select">
              <option value="asc">{{ t('ui.search.asc') }}</option>
              <option value="desc">{{ t('ui.search.desc') }}</option>
            </select>
          </div>
        </div>
        <div class="form-actions">
          <button type="button" class="btn btn-ghost" @click="reset">{{ t('ui.search.reset') }}</button>
        </div>
      </div>
    </div>
  </form>

  <div v-if="masked" class="alert alert-warning">
    <Icon name="eyeOff" :size="16" />
    <span>{{ t('ui.search.maskedNote') }}</span>
  </div>

  <template v-if="ran">
    <LoadingBlock v-if="loading" />
    <ErrorState v-else-if="error" :message="error" @retry="runSearch" />
    <template v-else>
      <div class="row">
        <span class="section-title">{{ t('ui.search.results') }}</span>
        <span class="chip">{{ t('ui.search.total', { count: total ?? 0 }) }}</span>
      </div>
      <div class="card">
        <EmptyState v-if="!list.items.value.length" icon="search" :title="t('ui.search.noneTitle')" :text="t('ui.search.noneText')" />
        <DataTable v-else :columns="columns" :rows="list.items.value" :row-key="(r) => r.id" :caption="t('ui.search.caption')">
          <template #cell-path="{ row }"><EntryLink :entry="row" /></template>
          <template #cell-size="{ row }">{{ formatBytes(row.size) }}</template>
          <template #cell-modified="{ row }"><span class="mono small">{{ formatTime(row.modified) }}</span></template>
          <template #cell-type="{ row }"><span class="mono xs muted clip" :title="row.mime ? visible(row.mime) : undefined">{{ visible(row.mime || row.ext || '—') }}</span></template>
        </DataTable>
      </div>
      <p v-if="list.moreError.value" class="alert alert-danger" role="alert">{{ list.moreError.value }}</p>
      <Pager :loading="list.loadingMore.value" :has-more="!!list.cursor.value" :shown="list.items.value.length" :total="total" @more="list.more" />
    </template>
  </template>
  <div v-else class="card">
    <EmptyState icon="search" :title="t('ui.search.startTitle')" :text="t('ui.search.startText')" />
  </div>
</template>
