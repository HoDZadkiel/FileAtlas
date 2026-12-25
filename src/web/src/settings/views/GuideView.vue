<script setup lang="ts">
// 使用教學：第一次設定的步驟（顯示目前做到哪裡）、連接 agent、可以怎麼問、變更如何執行。
import { computed, ref } from 'vue'
import CommandBox from '@/components/CommandBox.vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useLoader } from '@/composables/useLoader'
import { SETUP_STEP, label } from '@/utils/labels'
import { api, type ApiKeyInfo, type AuditItem, type FolderList, type ServiceStatus } from '../api'
import ConnectGuide from '../components/ConnectGuide.vue'

const tick = ref(0)
const { data, error, loading, reload } = useLoader(tick, async () => {
  const [folders, keys, calls, service] = await Promise.all([
    api.get<FolderList>('/config/targets'),
    api.get<{ items: ApiKeyInfo[] }>('/keys'),
    api.get<{ items: AuditItem[] }>('/audit', { status: 'ok', limit: 1 }),
    api.get<ServiceStatus>('/status'),
  ])
  const active = folders.items.filter((f) => f.enabled)
  return {
    folder: active.length > 0,
    service: service.responding,
    scan: active.some((f) => (f.files ?? 0) > 0),
    key: keys.items.some((k) => !k.revoked && !k.disabled),
    connect: calls.items.length > 0,
  }
})

const STEPS = [
  { id: 'folder', title: '加入資料夾', text: '選擇要讓 AI 查詢的資料夾。先用檔案不多、不重要的小資料夾試用，不要選整顆磁碟。', to: 'folders', link: '前往資料夾' },
  { id: 'service', title: '啟動服務', text: '服務負責掃描。想要登入電腦後自動執行，選「常駐」；只想暫時使用，選「臨時」。', to: 'service', link: '前往服務' },
  { id: 'scan', title: '掃描', text: '在資料夾清單按「立即掃描」，建立索引。之後會依排程自動更新。', to: 'folders', link: '前往資料夾' },
  { id: 'key', title: '建立 API key', text: '每個 agent 建立一把。第一次建議選 observe：只能查詢與提出建議，不能變更檔案。key 只會顯示一次。', to: 'keys', link: '前往 API key' },
  { id: 'connect', title: '連接 agent', text: '照下方「連接 agent」的步驟設定，再請 agent 查詢一次。', to: null, link: '' },
] as const
const state = computed(() => (id: keyof NonNullable<typeof data.value>) => (data.value ? label(SETUP_STEP, data.value[id] ? 'done' : 'todo') : null))

const FOLDER = '<資料夾位置>'
const ISOLATE = [
  { text: '在 Windows「設定」→「帳戶」→「其他使用者」新增一個標準帳號給 agent 用，例如 agent。不要設成系統管理員。' },
  { text: '不讓這個帳號存取資料夾。開啟 PowerShell，每個資料夾執行一次：', code: `icacls "${FOLDER}" /deny "agent:(OI)(CI)F"` },
  { text: '以這個帳號開啟另一個 PowerShell 視窗，在裡面安裝並執行 agent：', code: 'runas /user:agent powershell' },
  { text: 'FileAtlas 服務設為「常駐」，agent 改用網址連線：在上方「連接 agent」選「其他」，使用網址與 HTTP 標頭。' },
  { text: '在 agent 的 PowerShell 視窗確認擋住了，應該顯示拒絕存取：', code: `Get-ChildItem "${FOLDER}"` },
]

const PROMPTS = [
  '用 FileAtlas 列出我有哪些資料夾，並說明各放了什麼。',
  '用 FileAtlas 找出最近一週新增或修改的檔案。',
  '用 FileAtlas 找出重複的檔案，並建議可以保留哪一份。',
]
</script>

<template>
  <div class="page-head">
    <div>
      <h1>使用教學</h1>
      <p class="sub">照順序完成五個步驟，就能讓 AI 查詢你的檔案索引。AI 看不到檔案內容，也不能直接變更檔案。</p>
    </div>
    <div class="page-head-actions">
      <button type="button" class="btn btn-secondary" :disabled="loading" @click="tick += 1"><Icon name="refresh" :size="15" />重新整理</button>
    </div>
  </div>

  <ErrorState v-if="error" :message="error" @retry="reload" />

  <section class="card">
    <div class="card-head"><h2>開始使用</h2></div>
    <div class="card-body">
      <ol class="steps">
        <li v-for="s in STEPS" :key="s.id" class="stack-sm">
          <div class="row"><strong>{{ s.title }}</strong><StatusChip v-if="state(s.id)" :label="state(s.id)!" /></div>
          <span class="small">{{ s.text }}<template v-if="s.to">{{ ' ' }}<RouterLink :to="{ name: s.to }">{{ s.link }}</RouterLink></template></span>
        </li>
      </ol>
    </div>
  </section>

  <section class="card">
    <div class="card-head"><h2>連接 agent</h2></div>
    <div class="card-body stack">
      <p class="small muted">程式位置已經填好。把 <code>&lt;你的 API key&gt;</code> 換成建立 key 時顯示的內容；在建立完成的畫面上，下面的設定會直接帶入 key。key 等同密碼，不要傳給別人。</p>
      <ConnectGuide />
    </div>
  </section>

  <section class="card">
    <div class="card-head"><h2>避免 agent 繞過 FileAtlas</h2></div>
    <div class="card-body stack">
      <p>FileAtlas 不會把資料夾的實際位置告訴 agent。但能執行指令或讀寫檔案的 agent，仍可能自己在電腦上找到這些檔案。要確實擋住，讓 agent 用另一個 Windows 帳號執行：</p>
      <ol class="steps">
        <li v-for="s in ISOLATE" :key="s.text" class="stack-sm">
          <span>{{ s.text }}</span>
          <CommandBox v-if="s.code" :command="s.code" config />
        </li>
      </ol>
      <p class="small muted">要恢復存取，執行 <code>icacls "{{ FOLDER }}" /remove:d agent</code>。</p>
    </div>
  </section>

  <section class="card">
    <div class="card-head"><h2>可以這樣問 agent</h2></div>
    <div class="card-body stack-sm">
      <CommandBox v-for="p in PROMPTS" :key="p" :command="p" config />
    </div>
  </section>

  <section class="card">
    <div class="card-head"><h2>AI 想整理檔案時</h2></div>
    <div class="card-body stack-sm">
      <p>AI 只能提出計畫（Plan），列出要改名、搬移或移除哪些檔案。你看過並同意後才會執行。</p>
      <p>資料夾和 key 都要允許對應的權限，才能由 FileAtlas 執行；只有 observe 時，計畫只是建議。</p>
      <p>用「開始」功能表的「FileAtlas 命令列」查看並核准，把 <code>&lt;編號&gt;</code> 換成計畫編號：</p>
      <CommandBox command="fileatlas plan list" />
      <CommandBox command="fileatlas plan show <編號>" />
      <CommandBox command="fileatlas plan approve <編號>" />
    </div>
  </section>
</template>
