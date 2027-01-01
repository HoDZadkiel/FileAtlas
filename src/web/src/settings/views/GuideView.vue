<script setup lang="ts">
// 使用教學：第一次設定的步驟（顯示目前做到哪裡）、連接 agent、可以怎麼問、變更如何執行。
import { computed, ref } from 'vue'
import CommandBox from '@/components/CommandBox.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import Msg from '@/components/Msg.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import { t } from '@/i18n'
import { SETUP_STEP, label } from '@/utils/labels'
import { api, type ApiKeyInfo, type AuditItem, type FolderList, type ServiceStatus } from '../api'
import ConnectGuide from '../components/ConnectGuide.vue'
import { keyPlaceholder } from '../connect'

const tick = ref(0)
const { data, error, loading, reload } = useLoader(tick, async () => {
  const [folders, keys, calls] = await Promise.all([
    api.get<FolderList>('/config/targets'),
    api.get<{ items: ApiKeyInfo[] }>('/keys'),
    api.get<{ items: AuditItem[] }>('/audit', { status: 'ok', interface: 'agent', limit: 1 }),
  ])
  const active = folders.items.filter((f) => f.enabled)
  return {
    folder: active.length > 0,
    scan: active.some((f) => (f.files ?? 0) > 0),
    key: keys.items.some((k) => !k.revoked && !k.disabled),
    connect: calls.items.length > 0,
  }
})

const { data: service } = useLoader(tick, () => api.get<ServiceStatus>('/status')) // 比其他步驟慢，不讓它們一起等

const STEPS = [
  { id: 'folder', title: 'app.guide.step.folder.title', text: 'app.guide.step.folder.text', to: 'folders', link: 'app.guide.step.folder.link' },
  { id: 'service', title: 'app.guide.step.service.title', text: 'app.guide.step.service.text', to: 'service', link: 'app.guide.step.service.link' },
  { id: 'scan', title: 'app.guide.step.scan.title', text: 'app.guide.step.scan.text', to: 'folders', link: 'app.guide.step.scan.link' },
  { id: 'key', title: 'app.guide.step.key.title', text: 'app.guide.step.key.text', to: 'keys', link: 'app.guide.step.key.link' },
  { id: 'connect', title: 'app.guide.step.connect.title', text: 'app.guide.step.connect.text', to: null, link: '' },
] as const
const done = computed(() => ({ ...data.value, service: service.value?.responding }))
const state = computed(() => (id: (typeof STEPS)[number]['id']) => {
  const value = done.value[id]
  return value === undefined ? null : label(SETUP_STEP, value ? 'done' : 'todo')
})

const folder = computed(() => `<${t('app.guide.folderPlaceholder')}>`)
const restoreCommand = computed(() => `icacls "${folder.value}" /remove:d agent /T /C /L`)
const planNumber = computed(() => `<${t('app.guide.plan.number')}>`)
const inside = computed(() => `${folder.value}\\<${t('app.guide.isolate.subfolder')}>`)
const isolate = computed<{ text: string; codes?: string[] }[]>(() => [
  { text: t('app.guide.isolate.account') },
  { text: t('app.guide.isolate.deny'), codes: [
    // 第一行讓之後新增的項目繼承；第二行直接寫在每個項目上，已有自己權限或停用繼承的檔案才擋得住
    `icacls "${folder.value}" /deny "agent:(OI)(CI)F" /T /C /L`,
    `icacls "${folder.value}\\*" /deny "agent:F" /T /C /L`,
  ] },
  { text: t('app.guide.isolate.session') },
  { text: t('app.guide.isolate.resident') },
  { text: t('app.guide.isolate.check'), codes: [
    `Get-ChildItem "${folder.value}"`,
    `Get-ChildItem "${inside.value}"`,
    `Get-Content "${inside.value}\\<${t('app.guide.isolate.file')}>"`,
  ] },
])

const PROMPTS = ['app.guide.prompt.list', 'app.guide.prompt.recent', 'app.guide.prompt.duplicates']
</script>

<template>
  <div class="page-head">
    <div>
      <h1>{{ t('app.nav.guide') }}</h1>
      <p class="sub">{{ t('app.guide.intro') }}</p>
    </div>
    <div class="page-head-actions">
      <button type="button" class="btn btn-secondary" :disabled="loading" @click="tick += 1"><Icon name="refresh" :size="15" />{{ t('app.action.refresh') }}</button>
    </div>
  </div>

  <ErrorState v-if="error" :message="error" @retry="reload" />

  <section class="card">
    <div class="card-head"><h2>{{ t('app.guide.start') }}</h2></div>
    <div class="card-body">
      <ol class="steps">
        <li v-for="s in STEPS" :key="s.id" class="stack-sm">
          <div class="row"><strong>{{ t(s.title) }}</strong><StatusChip v-if="state(s.id)" :label="state(s.id)!" /></div>
          <span class="small">{{ t(s.text) }}<template v-if="s.to">{{ ' ' }}<RouterLink :to="{ name: s.to }">{{ t(s.link) }}</RouterLink></template></span>
        </li>
      </ol>
    </div>
  </section>

  <section class="card">
    <div class="card-head"><h2>{{ t('app.guide.connect') }}</h2></div>
    <div class="card-body stack">
      <p class="small muted"><Msg k="app.guide.connectNote" :params="{ placeholder: keyPlaceholder() }" /></p>
      <ConnectGuide />
    </div>
  </section>

  <section class="card">
    <div class="card-head"><h2>{{ t('app.guide.isolate.title') }}</h2></div>
    <div class="card-body stack">
      <p>{{ t('app.guide.isolate.intro') }}</p>
      <ol class="steps">
        <li v-for="s in isolate" :key="s.text" class="stack-sm">
          <span>{{ s.text }}</span>
          <CommandBox v-for="c in s.codes" :key="c" :command="c" config />
        </li>
      </ol>
      <p class="small muted"><Msg k="app.guide.isolate.restore" :params="{ command: restoreCommand }" /></p>
    </div>
  </section>

  <section class="card">
    <div class="card-head"><h2>{{ t('app.guide.ask') }}</h2></div>
    <div class="card-body stack-sm">
      <CommandBox v-for="p in PROMPTS" :key="p" :command="t(p)" config />
    </div>
  </section>

  <section class="card">
    <div class="card-head"><h2>{{ t('app.guide.plan.title') }}</h2></div>
    <div class="card-body stack-sm">
      <p>{{ t('app.guide.plan.propose') }}</p>
      <p>{{ t('app.guide.plan.perms') }}</p>
      <p><Msg k="app.guide.plan.approve" :params="{ placeholder: planNumber }" /></p>
      <CommandBox command="fileatlas plan list" />
      <CommandBox :command="`fileatlas plan show ${planNumber}`" />
      <CommandBox :command="`fileatlas plan approve ${planNumber}`" />
    </div>
  </section>
</template>
