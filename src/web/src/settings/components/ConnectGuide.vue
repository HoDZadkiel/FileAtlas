<script setup lang="ts">
// 各 agent 的連線步驟，可直接複製。剛建立 key 時由 KeysView 傳入明文；明文只留在畫面上，不寫入任何地方。
import { computed, ref } from 'vue'
import CommandBox from '@/components/CommandBox.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import { useLoader } from '@/composables/useLoader'
import { api, type ConnectInfo } from '../api'
import { agentGuides } from '../connect'

const props = defineProps<{ apiKey?: string }>()
const tick = ref(0)
const { data, error, loading, reload } = useLoader(tick, () => api.get<ConnectInfo>('/connect'))
const guides = computed(() => (data.value ? agentGuides(data.value, props.apiKey) : []))
const selected = ref('claude-desktop')
const guide = computed(() => guides.value.find((g) => g.id === selected.value))
</script>

<template>
  <LoadingBlock v-if="loading && !data" :rows="3" />
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <div v-else-if="guide" class="stack">
    <div class="field">
      <label for="connect-agent">要連線的 agent</label>
      <select id="connect-agent" v-model="selected" class="select">
        <option v-for="g in guides" :key="g.id" :value="g.id">{{ g.name }}</option>
      </select>
    </div>
    <ol class="steps">
      <li v-for="(s, i) in guide.steps" :key="`${guide.id}-${i}`" class="stack-sm">
        <span>{{ s.text }}</span>
        <CommandBox v-if="s.code" :key="s.code" :command="s.code" config />
      </li>
    </ol>
  </div>
</template>
