<script setup lang="ts">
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
import { dateInputToIso, formatBytes, formatNumber, formatTime } from '@/utils/format'

const route = useRoute()
const router = useRouter()
const { state, masked } = useSession()
const target = state.target as string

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
    { v: 'path', t: '路徑' },
    { v: 'name', t: '名稱' },
    { v: 'size', t: '大小' },
    { v: 'modified', t: '修改時間' },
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
    if (masked.value && (k === 'name_contains' || k === 'text')) continue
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

const columns: Column[] = [
  { key: 'path', label: '路徑', primary: true },
  { key: 'size', label: '大小', num: true },
  { key: 'modified', label: '修改時間', class: 'nowrap' },
  { key: 'type', label: '類型' },
]
</script>

<template>
  <div class="page-head">
    <div>
      <h1>搜尋</h1>
      <p class="sub">依檔名、內文、副檔名、標籤、路徑、大小與日期搜尋目前 target 的索引。</p>
    </div>
  </div>

  <form class="card" role="search" @submit.prevent="submit">
    <div class="card-body stack">
      <div class="row nowrap-row">
        <div class="input-icon grow">
          <Icon name="search" :size="17" />
          <label class="sr-only" for="q-name_contains">檔名包含</label>
          <input
            id="q-name_contains"
            v-model="form.name_contains"
            class="input"
            type="search"
            :disabled="masked"
            :placeholder="masked ? 'masked 模式不支援依檔名搜尋' : '檔名包含…'"
          />
        </div>
        <button type="button" class="btn btn-secondary" :aria-expanded="showAdvanced" aria-controls="adv" @click="showAdvanced = !showAdvanced">
          <Icon name="filter" :size="15" />條件<span v-if="activeFilters" class="chip tone-accent">{{ activeFilters }}</span>
        </button>
        <button class="btn" type="submit"><Icon name="search" :size="15" />搜尋</button>
      </div>

      <div v-show="showAdvanced" id="adv" class="stack">
        <hr class="divider" />
        <div class="form-grid">
          <div class="field">
            <label for="q-text">內文包含</label>
            <input id="q-text" v-model="form.text" class="input" type="text" :disabled="masked" :placeholder="masked ? 'masked 不支援' : '文件內的文字'" />
          </div>
          <div class="field">
            <label for="q-ext">副檔名</label>
            <input id="q-ext" v-model="form.ext" class="input" type="text" placeholder="例如 pdf" />
          </div>
          <div class="field">
            <label for="q-tag">標籤</label>
            <input id="q-tag" v-model="form.tag" class="input" type="text" placeholder="例如 document" />
          </div>
          <div class="field">
            <label for="q-path">限定路徑</label>
            <input id="q-path" v-model="form.path" class="input" type="text" placeholder="資料夾路徑" />
          </div>
          <div class="field">
            <label for="q-min">最小大小</label>
            <div class="row nowrap-row">
              <input id="q-min" v-model="minSize.n" class="input" type="number" min="0" step="any" inputmode="decimal" />
              <select v-model.number="minSize.unit" class="select" aria-label="最小大小單位"><option v-for="u in UNITS" :key="u.t" :value="u.v">{{ u.t }}</option></select>
            </div>
          </div>
          <div class="field">
            <label for="q-max">最大大小</label>
            <div class="row nowrap-row">
              <input id="q-max" v-model="maxSize.n" class="input" type="number" min="0" step="any" inputmode="decimal" />
              <select v-model.number="maxSize.unit" class="select" aria-label="最大大小單位"><option v-for="u in UNITS" :key="u.t" :value="u.v">{{ u.t }}</option></select>
            </div>
          </div>
          <div class="field">
            <label for="q-after">修改日期起</label>
            <input id="q-after" v-model="form.modified_after" class="input" type="date" />
          </div>
          <div class="field">
            <label for="q-before">修改日期迄</label>
            <input id="q-before" v-model="form.modified_before" class="input" type="date" />
          </div>
          <div class="field">
            <label for="q-sort">排序</label>
            <select id="q-sort" v-model="sort" class="select">
              <option v-for="o in sortOptions" :key="o.v" :value="o.v">{{ o.t }}</option>
            </select>
          </div>
          <div class="field">
            <label for="q-order">方向</label>
            <select id="q-order" v-model="order" class="select">
              <option value="asc">遞增</option>
              <option value="desc">遞減</option>
            </select>
          </div>
        </div>
        <div class="form-actions">
          <button type="button" class="btn btn-ghost" @click="reset">清除條件</button>
        </div>
      </div>
    </div>
  </form>

  <div v-if="masked" class="alert alert-warning">
    <Icon name="eyeOff" :size="16" />
    <span>masked 模式不支援依檔名或內文搜尋，也不能依名稱或路徑排序；標籤只有依副檔名／類型產生的。</span>
  </div>

  <template v-if="ran">
    <LoadingBlock v-if="loading" />
    <ErrorState v-else-if="error" :message="error" @retry="runSearch" />
    <template v-else>
      <div class="row">
        <span class="section-title">結果</span>
        <span class="chip">共 {{ formatNumber(total) }} 筆</span>
      </div>
      <div class="card">
        <EmptyState v-if="!list.items.value.length" icon="search" title="沒有符合的檔案" text="試著放寬條件，或改用其他關鍵字。" />
        <DataTable v-else :columns="columns" :rows="list.items.value" :row-key="(r) => r.id" caption="搜尋結果">
          <template #cell-path="{ row }"><EntryLink :entry="row" /></template>
          <template #cell-size="{ row }">{{ formatBytes(row.size) }}</template>
          <template #cell-modified="{ row }"><span class="mono small">{{ formatTime(row.modified) }}</span></template>
          <template #cell-type="{ row }"><span class="mono xs muted clip" :title="row.mime || undefined">{{ row.mime || row.ext || '—' }}</span></template>
        </DataTable>
      </div>
      <p v-if="list.moreError.value" class="alert alert-danger" role="alert">{{ list.moreError.value }}</p>
      <Pager :loading="list.loadingMore.value" :has-more="!!list.cursor.value" :shown="list.items.value.length" :total="total" @more="list.more" />
    </template>
  </template>
  <div v-else class="card">
    <EmptyState icon="search" title="輸入條件開始搜尋" text="結果依條件從索引查詢，網頁不會開啟或讀取任何檔案。" />
  </div>
</template>
