<script setup lang="ts">
// API key 清單：建立、修改權限與白名單、撤銷。明文只在建立後顯示一次。
import { computed, ref } from 'vue'
import DataTable, { type Column } from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import { DISPLAY_MODE, KEY_PRESET, KEY_STATE, REMOVE_LEVEL, label } from '@/utils/labels'
import { api, type ApiKeyInfo, type TargetInfo } from '../api'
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
const created = ref<{ name: string; plaintext: string } | null>(null)
const copied = ref(false)
const confirmRevoke = ref<string | null>(null)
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
  if (plaintext) created.value = { name: key.name, plaintext }
  tick.value += 1
}

async function copy(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text)
    copied.value = true
  } catch {
    copied.value = false
  }
}

async function revoke(name: string): Promise<void> {
  actionError.value = null
  try {
    await api.post(`/keys/${encodeURIComponent(name)}/revoke`)
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : String(err)
  }
  confirmRevoke.value = null
  tick.value += 1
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
    <div class="card-head"><h2>已建立 {{ created.name }}</h2></div>
    <div class="card-body stack-sm">
      <div class="alert alert-warning"><Icon name="alert" :size="16" /><span>key 只顯示這一次，關掉後無法再查看；請現在複製到 agent 的設定。</span></div>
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
          <template #cell-state="{ row }"><StatusChip :label="label(KEY_STATE, row.revoked ? 'revoked' : 'active')" /></template>
          <template #cell-perms="{ row }">
            <div class="row">
              <StatusChip :label="label(KEY_PRESET, row.preset)" />
              <StatusChip v-if="row.preset === 'custom'" :label="row.rename ? { text: '可改名搬移', tone: 'info' } : { text: '不可改名', tone: 'muted' }" />
              <StatusChip v-if="row.preset === 'custom'" :label="label(REMOVE_LEVEL, row.remove)" />
              <StatusChip :label="label(DISPLAY_MODE, row.display)" />
              <span v-if="row.can_trigger_scan" class="xs muted">可觸發掃描</span>
            </div>
          </template>
          <template #cell-scope="{ row }"><span class="small">{{ scopeText(row) }}</span></template>
          <template #cell-actions="{ row }">
            <div v-if="!row.revoked" class="row">
              <button type="button" class="btn btn-ghost btn-sm" @click="editing = row; mode = 'edit'; created = null">修改</button>
              <button v-if="confirmRevoke !== row.name" type="button" class="btn btn-ghost btn-sm" @click="confirmRevoke = row.name">撤銷</button>
              <template v-else>
                <button type="button" class="btn btn-sm" @click="revoke(row.name)">確定撤銷</button>
                <button type="button" class="btn btn-ghost btn-sm" @click="confirmRevoke = null">取消</button>
              </template>
            </div>
          </template>
        </DataTable>
      </section>
    </template>
  </template>
</template>
