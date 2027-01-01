<script setup lang="ts">
// API key 清單：建立、修改權限與白名單、重新產生、停用／啟用、撤銷。明文只在建立與重新產生後顯示一次。
import { computed, ref } from 'vue'
import DataTable, { type Column } from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import Msg from '@/components/Msg.vue'
import NameText from '@/components/NameText.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import { t } from '@/i18n'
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
const columns = computed<Column[]>(() => [
  { key: 'name', label: t('app.keys.name'), primary: true },
  { key: 'state', label: t('app.keys.state') },
  { key: 'perms', label: t('app.keys.perms') },
  { key: 'scope', label: t('app.keys.scope') },
  { key: 'actions', label: t('app.keys.actions'), class: 'nowrap' },
])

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
  const display = label(DISPLAY_MODE, l.display).text
  const parts = l.preset === 'custom'
    ? [t(l.rename ? 'app.keys.limitRenameYes' : 'app.keys.limitRenameNo'), label(REMOVE_LEVEL, l.remove).text, display]
    : [label(KEY_PRESET, l.preset).text, display]
  return parts.join(t('app.sep.list'))
}
</script>

<template>
  <div class="page-head">
    <div>
      <h1>API key</h1>
      <p class="sub">{{ t('app.keys.intro') }}</p>
    </div>
    <div v-if="mode === 'list'" class="page-head-actions">
      <label class="check"><input v-model="showRevoked" type="checkbox" />{{ t('app.keys.showRevoked') }}</label>
      <button type="button" class="btn" :disabled="!data" @click="mode = 'create'; created = null">{{ t('app.keys.createKey') }}</button>
    </div>
  </div>

  <section v-if="created" class="card">
    <div class="card-head"><h2>{{ t(created.renewed ? 'app.keys.renewed' : 'app.keys.created', { name: created.name }) }}</h2></div>
    <div class="card-body stack-sm">
      <div class="alert alert-warning"><Icon name="alert" :size="16" /><span>{{ t('app.keys.once') }}<template v-if="created.renewed"> {{ t('app.keys.oldInvalid') }}</template></span></div>
      <div class="secret">
        <code>{{ created.plaintext }}</code>
        <button type="button" class="btn btn-sm" @click="copy(created.plaintext)"><Icon :name="copied ? 'check' : 'copy'" :size="14" />{{ t(copied ? 'common.copied' : 'common.copy') }}</button>
      </div>
      <h3>{{ t('app.keys.connect') }}</h3>
      <p class="small muted">{{ t('app.keys.connectNote') }}</p>
      <ConnectGuide :api-key="created.plaintext" />
      <div class="form-actions"><button type="button" class="btn btn-secondary btn-sm" @click="created = null; copied = false">{{ t('app.keys.stored') }}</button></div>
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
        <EmptyState v-if="!rows.length" icon="lock" :title="t('app.keys.emptyTitle')" :text="t('app.keys.emptyText')" />
        <DataTable v-else :columns="columns" :rows="rows" :row-key="(k) => k.name" :caption="t('app.keys.caption')">
          <template #cell-name="{ row }"><span class="path">{{ row.name }}</span><div class="xs muted">{{ row.prefix }}…</div></template>
          <template #cell-state="{ row }"><StatusChip :label="label(KEY_STATE, row.revoked ? 'revoked' : row.disabled ? 'disabled' : 'active')" /></template>
          <template #cell-perms="{ row }">
            <div class="row">
              <StatusChip :label="label(KEY_PRESET, row.preset)" />
              <StatusChip v-if="row.preset === 'custom'" :label="row.rename ? { text: t('app.keys.canRename'), tone: 'info' } : { text: t('app.keys.noRename'), tone: 'muted' }" />
              <StatusChip v-if="row.preset === 'custom'" :label="label(REMOVE_LEVEL, row.remove)" />
              <StatusChip :label="label(DISPLAY_MODE, row.display)" />
              <span v-if="row.can_trigger_scan" class="xs muted">{{ t('app.keys.canScan') }}</span>
            </div>
            <template v-if="!row.revoked">
              <div v-for="l in row.limited" :key="l.target" class="xs limit">
                <Msg k="app.keys.limited" :params="{ target: l.target, limit: limitText(l) }"><template #folders="{ text }"><RouterLink :to="{ name: 'folders' }">{{ text }}</RouterLink></template></Msg>
              </div>
            </template>
          </template>
          <template #cell-scope="{ row }">
            <span class="small">{{ row.targets ? row.targets.join(t('app.sep.list')) : t('app.keys.allTargets') }}</span>
            <!-- 一個資料夾一行，不接成一句：名稱中的標點或由右至左的文字不能和別的資料夾混在一起 -->
            <template v-for="(dirs, target) in row.scope ?? {}" :key="target">
              <div class="xs muted">{{ t('app.keys.scopeOf', { target }) }}</div>
              <div v-for="d in dirs" :key="d" class="path scope-dir"><NameText :text="d || '/'" /></div>
            </template>
          </template>
          <template #cell-actions="{ row }">
            <div v-if="confirming?.name === row.name" class="stack-sm">
              <span class="small prewrap">{{ t(confirming?.what === 'rotate' ? 'app.keys.rotateRisk' : 'app.keys.revokeRisk') }}</span>
              <div class="row">
                <button type="button" class="btn btn-sm" :disabled="busy" @click="act(row.name, confirming!.what)">{{ t(confirming?.what === 'rotate' ? 'app.keys.confirmRotate' : 'app.keys.confirmRevoke') }}</button>
                <button type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="confirming = null">{{ t('app.action.cancel') }}</button>
              </div>
            </div>
            <div v-else-if="!row.revoked" class="row">
              <button type="button" class="btn btn-ghost btn-sm" @click="editing = row; mode = 'edit'; created = null">{{ t('app.action.edit') }}</button>
              <button type="button" class="btn btn-ghost btn-sm" @click="confirming = { name: row.name, what: 'rotate' }">{{ t('app.keys.rotate') }}</button>
              <button type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="act(row.name, row.disabled ? 'enable' : 'disable')">{{ t(row.disabled ? 'app.action.enable' : 'app.action.disable') }}</button>
              <button type="button" class="btn btn-ghost btn-sm" @click="confirming = { name: row.name, what: 'revoke' }">{{ t('app.keys.revoke') }}</button>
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
