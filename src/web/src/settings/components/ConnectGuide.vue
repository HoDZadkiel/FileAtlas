<script setup lang="ts">
// 各 agent 的連線步驟，可直接複製。剛建立 key 時由 KeysView 傳入明文；明文只留在畫面上，不寫入任何地方。
import { computed, ref } from 'vue'
import CommandBox from '@/components/CommandBox.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import Msg from '@/components/Msg.vue'
import { useLoader } from '@/composables/useLoader'
import { currentLanguage, t } from '@/i18n'
import { api, type ConnectInfo } from '../api'
import { agentGuides, fetchSkill, skillSteps, STDIO_ONLY, type ConnectMode } from '../connect'

const props = defineProps<{ apiKey?: string }>()
const tick = ref(0)
const { data, error, loading, reload } = useLoader(tick, () => api.get<ConnectInfo>('/connect'))
const mode = ref<ConnectMode>('http')
const selected = ref('claude-code')
const lanUrl = ref('') // 空白＝agent 在這台電腦
const guides = computed(() => (data.value ? agentGuides({ ...data.value, url: lanUrl.value || data.value.url }, props.apiKey, mode.value) : []))
const { data: skillText, error: skillError, reload: reloadSkill } = useLoader(currentLanguage, () => fetchSkill(currentLanguage()))
const skill = computed(() => skillSteps(selected.value, data.value?.windows ?? true, skillText.value ?? ''))
const guide = computed(() => guides.value.find((g) => g.id === selected.value))
</script>

<template>
  <LoadingBlock v-if="loading && !data" :rows="3" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <div v-else-if="guide" class="stack">
    <div class="field">
      <label for="connect-agent">{{ t('app.connect.agent') }}</label>
      <select id="connect-agent" v-model="selected" class="select">
        <option v-for="g in guides" :key="g.id" :value="g.id">{{ g.name }}</option>
      </select>
    </div>
    <p v-if="selected === STDIO_ONLY" class="small muted">{{ t('app.connect.desktopOnly') }}</p>
    <div v-else class="stack-sm">
      <div class="row">
        <span class="small muted">{{ t('app.connect.modeLabel') }}</span>
        <div class="segmented" role="group" :aria-label="t('app.connect.mode')">
          <button type="button" :aria-pressed="mode === 'http'" @click="mode = 'http'">{{ t('app.connect.modeHttp') }}</button>
          <button type="button" :aria-pressed="mode === 'stdio'" @click="mode = 'stdio'">{{ t('app.connect.modeStdio') }}</button>
        </div>
      </div>
      <div v-if="mode === 'http' && data?.lan_urls.length" class="field">
        <label for="connect-from">{{ t('app.connect.from') }}</label>
        <select id="connect-from" v-model="lanUrl" class="select">
          <option value="">{{ t('app.connect.thisComputer') }}</option>
          <option v-for="u in data.lan_urls" :key="u" :value="u">{{ t('app.connect.lanComputer', { url: u }) }}</option>
        </select>
        <span v-if="lanUrl" class="help">{{ t('app.connect.lanHelp') }}</span>
      </div>
      <p class="small muted">
        <template v-if="mode === 'http'"><Msg k="app.connect.httpNote"><template #service="{ text }"><RouterLink :to="{ name: 'service' }">{{ text }}</RouterLink></template></Msg>{{ ' ' }}<Msg v-if="!data?.lan_urls.length" k="app.connect.lanClosedNote"><template #settings="{ text }"><RouterLink :to="{ name: 'settings' }">{{ text }}</RouterLink></template></Msg></template>
        <Msg v-else k="app.connect.stdioNote"><template #service="{ text }"><RouterLink :to="{ name: 'service' }">{{ text }}</RouterLink></template></Msg>
      </p>
      <p v-if="mode === 'http' && !lanUrl" class="small muted">{{ t('app.connect.sharedNote') }}</p>
    </div>
    <ol class="steps">
      <li v-for="(s, i) in guide.steps" :key="`${guide.id}-${mode}-${i}`" class="stack-sm">
        <span>{{ s.text }}</span>
        <CommandBox v-if="s.code" :key="s.code" :command="s.code" config />
      </li>
    </ol>
    <template v-if="skill">
      <h3>{{ t('app.connect.skillTitle', { name: guide.name }) }}</h3>
      <p class="small muted">{{ t('app.connect.skillIntro') }}</p>
      <ol class="steps">
        <li v-for="s in skill" :key="s.text" class="stack-sm">
          <span>{{ s.text }}</span>
          <CommandBox v-if="s.code" :key="s.code" :command="s.code" config />
        </li>
      </ol>
      <ErrorState v-if="skillError" :message="skillError" @retry="reloadSkill" />
    </template>
  </div>
</template>
