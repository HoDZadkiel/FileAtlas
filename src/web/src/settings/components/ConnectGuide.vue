<script setup lang="ts">
// 各 agent 的連線步驟，可直接複製。剛建立 key 時由 KeysView 傳入明文；明文只留在畫面上，不寫入任何地方。
import { computed, ref } from 'vue'
import CommandBox from '@/components/CommandBox.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import { useLoader } from '@/composables/useLoader'
import { api, type ConnectInfo } from '../api'
import { agentGuides, skillSteps, STDIO_ONLY, type ConnectMode } from '../connect'

const props = defineProps<{ apiKey?: string }>()
const tick = ref(0)
const { data, error, loading, reload } = useLoader(tick, () => api.get<ConnectInfo>('/connect'))
const mode = ref<ConnectMode>('http')
const selected = ref('claude-code')
const lanUrl = ref('') // 空白＝agent 在這台電腦
const guides = computed(() => (data.value ? agentGuides({ ...data.value, url: lanUrl.value || data.value.url }, props.apiKey, mode.value) : []))
const skill = computed(() => skillSteps(selected.value, data.value?.windows ?? true))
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
    <p v-if="selected === STDIO_ONLY" class="small muted">Claude Desktop 不能連到本機網址，由它自行啟動 FileAtlas。</p>
    <div v-else class="stack-sm">
      <div class="row">
        <span class="small muted">連線方式：</span>
        <div class="segmented" role="group" aria-label="連線方式">
          <button type="button" :aria-pressed="mode === 'http'" @click="mode = 'http'">網址（建議）</button>
          <button type="button" :aria-pressed="mode === 'stdio'" @click="mode = 'stdio'">由 agent 啟動</button>
        </div>
      </div>
      <div v-if="mode === 'http' && data?.lan_urls.length" class="field">
        <label for="connect-from">agent 在哪台電腦</label>
        <select id="connect-from" v-model="lanUrl" class="select">
          <option value="">這台電腦</option>
          <option v-for="u in data.lan_urls" :key="u" :value="u">區域網路的其他電腦（{{ u }}）</option>
        </select>
        <span v-if="lanUrl" class="help">下面的步驟要在那台電腦上做。連不上時，先確認兩台電腦在同一個網路，再確認這台電腦的防火牆允許 FileAtlas；有多個網址時換一個試試。</span>
      </div>
      <p class="small muted">
        <template v-if="mode === 'http'">agent 連到執行中的 FileAtlas 服務。服務沒有執行就連不上，建議先在<RouterLink :to="{ name: 'service' }">服務</RouterLink>啟用「常駐」。改了服務的埠，這裡的設定也要更新。<template v-if="!data?.lan_urls.length">其他電腦要連線，先到<RouterLink :to="{ name: 'settings' }">設定</RouterLink>開放區域網路。</template></template>
        <template v-else>每個 agent 各自啟動一份 FileAtlas，服務沒有執行也能查詢。</template>
      </p>
    </div>
    <ol class="steps">
      <li v-for="(s, i) in guide.steps" :key="`${guide.id}-${mode}-${i}`" class="stack-sm">
        <span>{{ s.text }}</span>
        <CommandBox v-if="s.code" :key="s.code" :command="s.code" config />
      </li>
    </ol>
    <template v-if="skill">
      <h3>選用：讓 {{ guide.name }} 更常使用 FileAtlas</h3>
      <p class="small muted">agent 有時會改用命令列找檔案。加入這份 skill，它遇到檔案問題時會先想到 FileAtlas。</p>
      <ol class="steps">
        <li v-for="s in skill" :key="s.text" class="stack-sm">
          <span>{{ s.text }}</span>
          <CommandBox v-if="s.code" :key="s.code" :command="s.code" config />
        </li>
      </ol>
    </template>
  </div>
</template>
