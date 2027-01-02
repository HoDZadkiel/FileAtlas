<script setup lang="ts">
// 計畫確認視窗（D54）：由服務開啟的獨立小視窗，只在這裡能核准 Plan；含永久刪除的只能在 CLI。
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import CommandBox from '@/components/CommandBox.vue'
import DataTable, { type Column } from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import brand from '@/assets/icon-small.svg'
import Icon from '@/components/Icon.vue'
import IndexNotice from '@/components/IndexNotice.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import NameText from '@/components/NameText.vue'
import StatusChip from '@/components/StatusChip.vue'
import { t } from '@/i18n'
import { formatBytes, formatNumber } from '@/utils/format'
import { label, OP_STATUS, opKey, OPS, PLAN_STATUS } from '@/utils/labels'
import { visible } from '@/utils/visible'
import { api, type PendingPlan, type PlanDetail } from '../api'

const READY_MS = 1000
const CLOSE_SECONDS = 5
const REFRESH_MS = 2000 // 要比後端 ApprovalPrompter 的檢查間隔短
const pending = ref<PendingPlan[]>([])
const plan = ref<PlanDetail | null>(null)
const loadError = ref<string | null>(null)
const actionError = ref<string | null>(null)
const busy = ref(false)
const ready = ref(false) // 視窗突然出現時，原本要點別處的那一下不能變成核准
const keyboard = ref(false) // 用鍵盤按了「同意執行」：要先勾選
const checked = ref(false)
const checkbox = ref<HTMLInputElement | null>(null)
const closing = ref<number | null>(null) // 幾秒後自動關閉
const loaded = ref(false)
const heading = ref<HTMLElement | null>(null)
const page = ref<HTMLElement | null>(null)
const list = ref<HTMLElement | null>(null)
const note = ref<HTMLElement | null>(null)
const noteLong = ref(false) // 說明超出限制的高度：要讓使用者知道還有內容
const noteOpen = ref(false)
const title = ref<HTMLElement | null>(null)
const off = ref<number[]>([]) // 使用者取消勾選的步驟（D64）
let asked = 0 // 最後一次查詢：較早的回應不能蓋掉剛改的勾選

const waiting = computed(() => plan.value?.status === 'pending_approval')
const others = computed(() => pending.value.filter((p) => p.id !== plan.value?.id))
const running = computed(() => ['approved', 'executing'].includes(plan.value?.status ?? ''))
const failedOps = computed(() => plan.value?.ops.filter((o) => o.error) ?? [])
type Op = PlanDetail['ops'][number]
const picking = computed(() => waiting.value && !plan.value!.permanent && !plan.value!.whole && plan.value!.ops.length > 1) // 只有一步時，取消就是拒絕
/** 不會執行（或沒有執行）的步驟。blocked_by：需要的那一步取消了，由後端判斷。 */
const dropped = (o: Op): boolean => o.status === 'cancelled' || (waiting.value && (off.value.includes(o.seq) || o.blocked_by !== null))
const kept = computed(() => plan.value?.ops.filter((o) => !dropped(o)) ?? [])
/** 數量與警告由後端依勾選重新計算；還沒收到這次勾選的結果時不能核准。 */
const counted = computed(() => [...off.value].sort((a, b) => a - b).join() === plan.value?.skip.join())
/** 由系統計算的操作摘要，放在 agent 的說明之前。 */
const summary = computed(() => {
  const out: Record<string, number> = {}
  for (const o of kept.value) for (const k of o.replace ? [opKey(o), 'replace'] : [opKey(o)]) out[k] = (out[k] ?? 0) + 1
  return Object.entries(out)
})
const columns = computed<Column[]>(() => [
  ...(picking.value ? [{ key: 'pick', label: t('app.approve.col.pick') }] : []),
  { key: 'op', label: t('app.approve.col.op') },
  { key: 'source', label: t('app.approve.col.file'), primary: true },
  { key: 'size', label: t('app.approve.col.size'), num: true },
])
let timer: ReturnType<typeof setTimeout> | undefined
let readyTimer: ReturnType<typeof setTimeout> | undefined
let closeTimer: ReturnType<typeof setInterval> | undefined
const message = (err: unknown): string => (err instanceof Error ? err.message : String(err))

// 焦點不放在按鈕：正在打字時跳出視窗，按到 Enter 也不會核准
watch(() => loaded.value && plan.value?.id, () => {
  heading.value?.focus({ preventScroll: true })
  ready.value = keyboard.value = checked.value = noteOpen.value = false
  clearTimeout(readyTimer)
  readyTimer = setTimeout(() => (ready.value = true), READY_MS)
  void nextTick(() => { // 先收合，再量高度
    // 捲動位置不能留給下一份計畫：它的警告與操作會一開始就在畫面外
    for (const box of [page.value, list.value, note.value, title.value]) if (box) box.scrollTop = 0
    noteLong.value = !!note.value && note.value.scrollHeight > note.value.clientHeight
  })
}, { flush: 'post' })

// 執行完成、或在別處（例如 CLI）拒絕後自動關閉；失敗時留著，讓使用者看到原因
watch(() => [plan.value?.id, plan.value?.status], () => {
  clearInterval(closeTimer)
  closing.value = null
  if (!['succeeded', 'rejected'].includes(plan.value?.status ?? '')) return
  closing.value = CLOSE_SECONDS
  closeTimer = setInterval(() => {
    closing.value = (closing.value ?? 1) - 1
    if (closing.value > 0) return
    void leave()
  }, 1000)
})

async function open(id: number): Promise<void> {
  const changed = plan.value?.id !== id
  const skip = changed ? [] : off.value
  const turn = ++asked
  const next = await api.get<PlanDetail>(`/approvals/${id}`, skip.length ? { skip: skip.join() } : undefined)
  if (turn !== asked) return
  plan.value = next
  if (!changed) return
  actionError.value = null
  off.value = []
}

/** 改變勾選後，立刻請後端重新計算數量、警告與一起取消的步驟。 */
async function pick(seqs: number[]): Promise<void> {
  off.value = seqs
  try {
    await open(plan.value!.id)
    loadError.value = null
  } catch (err) {
    loadError.value = message(err)
  }
}
const toggle = (o: Op) => pick(off.value.includes(o.seq) ? off.value.filter((n) => n !== o.seq) : [...off.value, o.seq])

async function refresh(): Promise<void> {
  try {
    pending.value = (await api.get<{ items: PendingPlan[] }>('/approvals')).items
    const id = plan.value?.id ?? pending.value[0]?.id
    if (id !== undefined && (!plan.value || waiting.value || running.value)) await open(id)
    loadError.value = null
  } catch (err) {
    loadError.value = message(err)
  } finally {
    loaded.value = true
  }
}

async function act(run: () => Promise<unknown>): Promise<void> {
  busy.value = true
  actionError.value = null
  try {
    await run()
  } catch (err) {
    actionError.value = message(err)
  } finally {
    busy.value = false
  }
  await refresh()
}

const approve = (p: PlanDetail) => act(() => api.post(`/approvals/${p.id}/approve`, undefined, { files: p.removal.files, skip: p.ops.filter(dropped).map((o) => o.seq) }))

/** 鍵盤觸發的 click，detail 是 0：可能是正在別處打字的 Enter 或空白鍵，所以要先勾選才算。 */
async function onApprove(e: MouseEvent, p: PlanDetail): Promise<void> {
  if (e.detail === 0 && !checked.value) {
    keyboard.value = true
    await nextTick()
    checkbox.value?.focus()
    return
  }
  await approve(p)
}
/** 視窗沒有標題列，拒絕就是關閉；還有別份計畫時換下一份。 */
async function reject(p: PlanDetail): Promise<void> {
  await act(() => api.post(`/approvals/${p.id}/reject`))
  if (!actionError.value) await leave()
}
const show = (id: number) => act(() => open(id))
const close = () => act(() => api.post('/close'))
async function leave(): Promise<void> {
  clearInterval(closeTimer)
  closing.value = null
  const next = others.value[0]
  await (next ? show(next.id) : close())
}

document.title = t('app.approve.window')
let left = false
async function poll(): Promise<void> {
  if (!busy.value) await refresh()
  if (!left) timer = setTimeout(poll, REFRESH_MS)
}
void poll()
onBeforeUnmount(() => {
  left = true
  clearTimeout(timer)
  clearTimeout(readyTimer)
  clearInterval(closeTimer)
})
</script>

<template>
  <main ref="page" class="page approve-page">
    <LoadingBlock v-if="!loaded" :rows="6" />
    <template v-else-if="loadError && !plan">
      <ErrorState :message="loadError" heading @retry="refresh" />
      <div class="approve-bar"><button type="button" class="btn btn-secondary" @click="close">{{ t('app.approve.close') }}</button></div>
    </template>
    <template v-else-if="!plan">
      <div class="row approve-head"><img class="brand-mark" :src="brand" alt="" /><h1>{{ t('app.approve.window') }}</h1></div>
      <EmptyState icon="plan" :title="t('app.approve.none')" />
      <div class="approve-bar"><button type="button" class="btn btn-secondary" @click="close">{{ t('app.approve.close') }}</button></div>
    </template>
    <template v-else>
      <div class="row approve-head">
        <img class="brand-mark" :src="brand" alt="" />
        <h1 ref="heading" tabindex="-1">{{ t('app.approve.heading') }}</h1>
        <StatusChip :label="label(PLAN_STATUS, plan.status)" size="lg" />
      </div>
      <div class="stack-sm">
        <!-- 名稱是 agent 取的：要寫明，高度也有限制，不能冒充系統的訊息或把警告推到畫面外 -->
        <div class="approve-title">
          <span id="h-title" class="small muted">{{ t('app.approve.name', { id: plan.id }) }}</span>
          <div ref="title" class="approve-title-text" tabindex="0" role="region" aria-labelledby="h-title">{{ plan.title }}</div>
        </div>
        <div class="row approve-summary">
          <span v-for="[op, n] in summary" :key="op" class="chip chip-lg" :class="`tone-${label(OPS, op).tone}`">{{ label(OPS, op).text }} {{ formatNumber(n) }}</span>
        </div>
        <p class="small muted">{{ t('app.approve.from', { caller: visible(plan.caller ?? '—'), target: plan.target }) }} <span class="path"><NameText :text="plan.root" /></span></p>
      </div>

      <template v-if="waiting">
        <div v-if="plan.permanent" class="alert alert-danger" role="note"><Icon name="alert" :size="16" /><span>{{ t('app.approve.permanent', { count: plan.permanent_files }) }}</span></div>
        <div v-if="plan.removal.files || plan.folder_removal" class="alert alert-warning" role="note"><Icon name="alert" :size="16" /><span><strong>{{ t('app.approve.removal', { count: plan.removal.files, size: formatBytes(plan.removal.bytes) }) }}</strong>{{ ' ' }}{{ t('app.approve.removalNote') }}{{ plan.folder_removal ? ` ${t('app.approve.unindexed')}` : '' }}{{ plan.removal.unindexed || !plan.removal.unindexed_complete ? ` ${t(plan.removal.unindexed_complete ? 'app.approve.unindexedFound' : 'app.approve.unindexedAtLeast', { count: plan.removal.unindexed })}` : '' }}</span></div>
        <div v-if="plan.problems.length" class="alert alert-danger" role="alert">
          <Icon name="alert" :size="16" />
          <div class="stack-sm"><span>{{ t(picking ? 'app.approve.problemsPick' : 'app.approve.problems') }}</span><span v-for="p in plan.problems.slice(0, 5)" :key="p" class="path"><NameText :text="p" /></span></div>
        </div>
        <div v-if="!plan.permanent && plan.ops.length > 1 && plan.ops.some((o) => o.locked)" class="alert alert-neutral" role="note"><Icon name="info" :size="16" /><span>{{ t('app.approve.locked') }}</span></div>
        <IndexNotice :index="plan.index" />
        <CommandBox v-if="plan.permanent" :command="`fileatlas plan approve ${plan.id}`" />
      </template>
      <div v-else-if="running" class="alert alert-info" role="status"><Icon name="clock" :size="16" /><span>{{ t(plan.service_running ? 'app.approve.running' : 'app.approve.noService') }}</span></div>
      <div v-else-if="plan.status === 'succeeded'" class="alert alert-info" role="status"><Icon name="check" :size="16" /><span>{{ t('app.approve.done') }}{{ ' ' }}{{ kept.length < plan.ops.length ? `${t('app.approve.skipped', { count: plan.ops.length - kept.length })} ` : '' }}{{ plan.permanent ? '' : t('app.approve.undo', { command: `fileatlas plan undo ${plan.id}` }) }}</span></div>
      <div v-else-if="plan.status === 'rejected'" class="alert alert-neutral" role="status"><Icon name="info" :size="16" /><span>{{ t('app.approve.rejected') }}</span></div>
      <div v-else class="alert alert-danger" role="alert">
        <Icon name="alert" :size="16" />
        <div class="stack-sm"><span>{{ t('app.approve.failed') }}</span><span v-if="plan.notes" class="prewrap">{{ plan.notes }}</span><span v-for="o in failedOps.slice(0, 5)" :key="o.seq" class="path prewrap">#{{ o.seq }} {{ o.error }}</span></div>
      </div>
      <div v-if="actionError || loadError" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ actionError ?? loadError }}</span></div>

      <!-- 說明是 agent 寫的：高度有限制，不能把上面的警告與下面的清單推到畫面外 -->
      <section v-if="plan.rationale" class="approve-note" aria-labelledby="h-note">
        <h2 id="h-note">{{ t('app.approve.note') }}</h2>
        <div id="note-text" ref="note" class="approve-note-text" :class="{ open: noteOpen }" tabindex="0" role="region" aria-labelledby="h-note">
          <p class="prewrap">{{ plan.rationale }}</p>
        </div>
        <button v-if="noteLong" type="button" class="btn btn-ghost btn-sm" aria-controls="note-text" :aria-expanded="noteOpen" @click="noteOpen = !noteOpen">{{ t(noteOpen ? 'app.approve.noteLess' : 'app.approve.noteMore') }}</button>
      </section>

      <section class="card approve-list" aria-labelledby="h-ops">
        <div class="card-head"><h2 id="h-ops">{{ t('app.approve.ops') }}</h2><span class="meta">{{ kept.length < plan.ops.length ? t('app.approve.picked', { n: formatNumber(kept.length), total: formatNumber(plan.ops.length) }) : t('app.approve.items', { count: plan.ops.length }) }}</span>
          <button v-if="picking" type="button" class="btn btn-ghost btn-sm" @click="pick(off.length ? [] : plan.ops.filter((o) => !o.locked).map((o) => o.seq))">{{ t(off.length ? 'app.approve.pickAll' : 'app.approve.pickNone') }}</button></div>
        <div ref="list" class="approve-ops" tabindex="0" role="region" aria-labelledby="h-ops">
          <DataTable :columns="columns" :rows="plan.ops" :row-key="(o) => o.seq" :row-class="(o) => (dropped(o) ? 'op-off' : undefined)" :caption="t('app.approve.ops')">
            <template #cell-pick="{ row }"><label class="check"><input type="checkbox" :checked="!dropped(row)" :disabled="row.blocked_by !== null || (row.locked && !off.includes(row.seq))" :aria-label="t('app.approve.pick', { n: row.seq, name: row.source ?? row.dest ?? '' })" @change="toggle(row)" />#{{ row.seq }}</label></template>
            <template #cell-op="{ row }">
              <StatusChip :label="label(OPS, opKey(row))" />
              <StatusChip v-if="row.replace" :label="label(OPS, 'replace')" />
              <StatusChip v-if="row.status === 'cancelled'" :label="label(OP_STATUS, 'cancelled')" />
            </template>
            <template #cell-source="{ row }">
              <span class="path"><NameText :text="row.source ?? row.dest ?? '—'" /></span>
              <template v-if="row.source && row.dest"><span class="arrow">→</span><span class="path"><NameText :text="row.dest" /></span></template>
              <div v-if="row.blocked_by !== null" class="small">{{ t('app.approve.blocked', { n: row.blocked_by }) }}</div>
            </template>
            <template #cell-size="{ row }">{{ row.size === null ? '—' : formatBytes(row.size) }}</template>
          </DataTable>
        </div>
      </section>

      <section v-if="others.length" class="stack-sm">
        <p class="small muted">{{ t('app.approve.others', { count: others.length }) }}</p>
        <div class="row approve-others"><button v-for="o in others" :key="o.id" type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="show(o.id)">#{{ o.id }} <span class="clip">{{ o.title }}</span></button></div>
      </section>

      <div class="approve-bar">
        <template v-if="waiting">
          <label v-if="keyboard" class="check approve-check"><input ref="checkbox" v-model="checked" type="checkbox" />{{ t('app.approve.keyboard') }}</label>
          <span v-else class="small muted">{{ t(plan.permanent ? 'app.approve.closeNote' : kept.length ? 'app.approve.rejectNote' : 'app.approve.noneLeft') }}</span>
          <button type="button" class="btn btn-secondary" :disabled="busy || !ready" @click="reject(plan)">{{ t('app.approve.reject') }}</button>
          <!-- 永久刪除要到 CLI 核准：只有「拒絕」的話，沒辦法留著計畫離開 -->
          <button v-if="plan.permanent" type="button" class="btn btn-secondary" :disabled="busy" @click="close">{{ t('app.approve.close') }}</button>
          <button v-if="!plan.permanent" type="button" class="btn btn-confirm" :disabled="busy || !ready || !counted || !kept.length || plan.problems.length > 0" @click="onApprove($event, plan)">{{ t('app.approve.approve') }}</button>
        </template>
        <template v-else>
          <span v-if="closing !== null" class="small muted">{{ t(others.length ? 'app.approve.nextIn' : 'app.approve.closeIn', { count: closing }) }}</span>
          <button type="button" class="btn btn-secondary" :disabled="busy" @click="close">{{ t('app.approve.close') }}</button>
        </template>
      </div>
    </template>
  </main>
</template>
