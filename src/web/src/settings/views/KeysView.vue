<script setup lang="ts">
// API key 清單：建立、修改權限與白名單、重新產生、停用／啟用、撤銷。明文只在建立與重新產生後顯示一次。
import { computed, ref } from 'vue'
import DataTable, { type Column } from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import { DISPLAY_MODE, KEY_PRESET, KEY_STATE, REMOVE_LEVEL, label } from '@/utils/labels'
import { api, type ApiKeyInfo, type KeyLimit, type TargetInfo } from '../api'
import ConnectGuide from '../components/ConnectGuide.vue'
import KeyForm from '../components/KeyForm.vue'

const tick = ref(0)
const { data, error, loading, reload } = useLoader(tick, async () => {
  const [keys, targets] = await Promise.all([
    api.get<{ items: ApiKeyInfo[] }>('/keys'),
    api.get<{ items: TargetInfo[] }>('/targets'),
  ])
  return { keys: keys.items, targets: targets.items }
})

const showRevoked = ref(false)
const mode = ref<'list' | 'create' | 'edit'>('list')
const editing = ref<ApiKeyInfo | null>(null)
const created = ref<{ name: string; plaintext: string; renewed: boolean } | null>(null)
const copied = ref(false)
const confirming = ref<{ name: string; what: 'rotate' | 'revoke' } | null>(null)
const busy = ref(false)
const actionError = ref<string | null>(null)

const rows = computed(() => (data.value?.keys ?? []).filter((k) => showRevoked.value || !k.revoked))
const columns: Column[] = [
  { key: 'name', label: '名稱', primary: true },
  { key: 'state', label: '狀態' },
  { key: 'perms', label: '權限' },
  { key: 'scope', label: '範圍' },
  { key: 'actions', label: '操作', class: 'nowrap' },
]

function scopeText(k: ApiKeyInfo): string {
  const targets = k.targets ? k.targets.join('、') : '全部 target'
  if (!k.scope) return targets
  const dirs = Object.entries(k.scope).map(([t, ps]) => `${t}：${ps.map((p) => p || '/').join('、')}`)
  return `${targets}｜白名單 ${dirs.join('；')}`
}

function saved(key: ApiKeyInfo, plaintext: string | null): void {
  mode.value = 'list'
  editing.value = null
  if (plaintext) show(key.name, plaintext, false)
  tick.value += 1
}

function show(name: string, plaintext: string, renewed: boolean): void {
  created.value = { name, plaintext, renewed }
  copied.value = false
}

async function copy(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text)
    copied.value = true
  } catch {
    copied.value = false
  }
}

async function act(name: string, what: 'rotate' | 'revoke' | 'disable' | 'enable'): Promise<void> {
  actionError.value = null
  busy.value = true
  try {
    const r = await api.post<{ plaintext?: string }>(`/keys/${encodeURIComponent(name)}/${what}`)
    if (r.plaintext) show(name, r.plaintext, true)
    else if (created.value?.name === name) created.value = null
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
  }
  confirming.value = null
  tick.value += 1
}

function limitText(l: KeyLimit): string {
  const parts = [`改名搬移${l.rename ? '可以' : '不可'}`, label(REMOVE_LEVEL, l.remove).text, label(DISPLAY_MODE, l.display).text]
  return l.preset === 'custom' ? parts.join('、') : `${label(KEY_PRESET, l.preset).text}、${label(DISPLAY_MODE, l.display).text}`
}
</script>

<template>
  <div class="page-head">
    <div>
      <h1>API key</h1>
      <p class="sub">每個 agent 一把 key：決定它能看哪些資料夾、能提出哪些變更。核准 Plan 仍只在 CLI。</p>
    </div>
    <div v-if="mode === 'list'" class="page-head-actions">
      <label class="check"><input v-model="showRevoked" type="checkbox" />顯示已撤銷</label>
      <button type="button" class="btn" :disabled="!data" @click="mode = 'create'; created = null">建立 key</button>
    </div>
  </div>

  <section v-if="created" class="card">
    <div class="card-head"><h2>{{ created.renewed ? '已重新產生' : '已建立' }} {{ created.name }}</h2></div>
    <div class="card-body stack-sm">
      <div class="alert alert-warning"><Icon name="alert" :size="16" /><span>key 只顯示這一次，關掉後無法再查看；請現在複製到 agent 的設定。<template v-if="created.renewed">舊的 key 已失效。</template></span></div>
      <div class="secret">
        <code>{{ created.plaintext }}</code>
        <button type="button" class="btn btn-sm" @click="copy(created.plaintext)"><Icon :name="copied ? 'check' : 'copy'" :size="14" />{{ copied ? '已複製' : '複製' }}</button>
      </div>
      <h3>連接 agent</h3>
      <p class="small muted">下面的設定已經帶入這把 key，可以直接複製。</p>
      <ConnectGuide :api-key="created.plaintext" />
      <div class="form-actions"><button type="button" class="btn btn-secondary btn-sm" @click="created = null; copied = false">我已保存</button></div>
    </div>
  </section>

  <LoadingBlock v-if="loading && !data" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <template v-else-if="data">
    <KeyForm v-if="mode === 'create'" :targets="data.targets" @saved="saved" @cancel="mode = 'list'" />
    <KeyForm v-else-if="mode === 'edit' && editing" :key="editing.name" :targets="data.targets" :editing="editing" @saved="saved" @cancel="mode = 'list'" />
    <template v-else>
      <div v-if="actionError" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ actionError }}</span></div>
      <section class="card">
        <EmptyState v-if="!rows.length" icon="lock" title="還沒有 API key" text="建立一把 key，貼到 agent 的 MCP 設定即可開始使用。" />
        <DataTable v-else :columns="columns" :rows="rows" :row-key="(k) => k.name" caption="API key 清單">
          <template #cell-name="{ row }"><span class="path">{{ row.name }}</span><div class="xs muted">{{ row.prefix }}…</div></template>
          <template #cell-state="{ row }"><StatusChip :label="label(KEY_STATE, row.revoked ? 'revoked' : row.disabled ? 'disabled' : 'active')" /></template>
          <template #cell-perms="{ row }">
            <div class="row">
              <StatusChip :label="label(KEY_PRESET, row.preset)" />
              <StatusChip v-if="row.preset === 'custom'" :label="row.rename ? { text: '可改名搬移', tone: 'info' } : { text: '不可改名', tone: 'muted' }" />
              <StatusChip v-if="row.preset === 'custom'" :label="label(REMOVE_LEVEL, row.remove)" />
              <StatusChip :label="label(DISPLAY_MODE, row.display)" />
              <span v-if="row.can_trigger_scan" class="xs muted">可觸發掃描</span>
            </div>
            <template v-if="!row.revoked">
              <div v-for="l in row.limited" :key="l.target" class="xs limit">
                {{ l.target }} 的資料夾上限較低，實際是：{{ limitText(l) }}。<RouterLink :to="{ name: 'folders' }">修改資料夾權限</RouterLink>
              </div>
            </template>
          </template>
          <template #cell-scope="{ row }"><span class="small">{{ scopeText(row) }}</span></template>
          <template #cell-actions="{ row }">
            <div v-if="confirming?.name === row.name" class="stack-sm">
              <span class="small prewrap">{{ confirming?.what === 'rotate' ? '舊的 key 會立即失效，要更新 agent 的設定。權限與範圍不變。' : '撤銷後無法恢復，名稱也不能再用。只想暫停時請改用停用。' }}</span>
              <div class="row">
                <button type="button" class="btn btn-sm" :disabled="busy" @click="act(row.name, confirming!.what)">{{ confirming?.what === 'rotate' ? '確定重新產生' : '確定撤銷' }}</button>
                <button type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="confirming = null">取消</button>
              </div>
            </div>
            <div v-else-if="!row.revoked" class="row">
              <button type="button" class="btn btn-ghost btn-sm" @click="editing = row; mode = 'edit'; created = null">修改</button>
              <button type="button" class="btn btn-ghost btn-sm" @click="confirming = { name: row.name, what: 'rotate' }">重新產生</button>
              <button type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="act(row.name, row.disabled ? 'enable' : 'disable')">{{ row.disabled ? '啟用' : '停用' }}</button>
              <button type="button" class="btn btn-ghost btn-sm" @click="confirming = { name: row.name, what: 'revoke' }">撤銷</button>
            </div>
          </template>
        </DataTable>
      </section>
    </template>
  </template>
</template>

<style scoped>
.limit { max-width: 44ch; margin-top: 6px; white-space: normal; color: var(--tone-warning-fg); }
</style>
