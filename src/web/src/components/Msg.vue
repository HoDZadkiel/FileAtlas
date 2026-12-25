<script setup lang="ts">
// 顯示一段含格式的翻譯文字：`程式碼`、**粗體**、[連結文字](slot 名稱)。全部以文字插值輸出（不用 v-html）。
// 連結由同名 slot 決定元件，文字留在語言檔，譯者可以調整語序。參數最後才代入，內容不會被當成格式。
import { computed } from 'vue'
import { formatNumber, t } from '@/i18n'

const props = defineProps<{ k: string; params?: Record<string, unknown> }>()
interface Part { kind: 'text' | 'code' | 'bold' | 'link'; text: string; slot: string }

const parts = computed<Part[]>(() => {
  const params = props.params ?? {}
  const values: Record<string, unknown> = typeof params.count === 'number' ? { n: formatNumber(params.count), ...params } : params
  const marks = Object.fromEntries(Object.keys(values).filter((k) => k !== 'count').map((k) => [k, `\uE000${k}\uE000`]))
  const raw = t(props.k, 'count' in params ? { ...marks, count: params.count } : marks)
  const fill = (s: string): string => s.replace(/\uE000(\w+)\uE000/g, (_, k: string) => String(values[k]))
  return raw.split(/(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\(\w+\))/).filter(Boolean).map((s): Part => {
    if (s.length > 2 && s.startsWith('`')) return { kind: 'code', text: fill(s.slice(1, -1)), slot: '' }
    if (s.length > 4 && s.startsWith('**')) return { kind: 'bold', text: fill(s.slice(2, -2)), slot: '' }
    const link = /^\[([^\]]+)\]\((\w+)\)$/.exec(s)
    return link ? { kind: 'link', text: fill(link[1]!), slot: link[2]! } : { kind: 'text', text: fill(s), slot: '' }
  })
})
</script>

<template>
  <template v-for="(p, i) in parts" :key="i"><code v-if="p.kind === 'code'">{{ p.text }}</code><strong v-else-if="p.kind === 'bold'">{{ p.text }}</strong><slot v-else-if="p.kind === 'link'" :name="p.slot" :text="p.text">{{ p.text }}</slot><template v-else>{{ p.text }}</template></template>
</template>
