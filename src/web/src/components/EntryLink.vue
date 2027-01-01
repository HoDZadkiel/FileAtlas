<script setup lang="ts">
// 檔案 → 檔案詳情；資料夾 → 瀏覽該資料夾。顯示的名稱／路徑一律是後端給的（masked 時即為假名）。
import { computed } from 'vue'
import type { EntryView } from '@/api/types'
import Icon from './Icon.vue'
import NameText from './NameText.vue'

const props = withDefaults(defineProps<{ entry: Pick<EntryView, 'id' | 'kind' | 'path' | 'name'>; show?: 'path' | 'name'; icon?: boolean; map?: boolean }>(), {
  show: 'path',
  icon: true,
})

const to = computed(() =>
  props.entry.kind === 'dir'
    ? { name: 'browse', query: { ...(props.entry.path ? { path: props.entry.path } : {}), ...(props.map ? { view: 'map' } : {}) } }
    : { name: 'file', query: { id: String(props.entry.id) } },
)
const text = computed(() => {
  const t = props.show === 'name' ? props.entry.name : props.entry.path || props.entry.name || '/'
  return props.entry.kind === 'dir' && props.show === 'name' ? `${t}/` : t
})
</script>

<template>
  <span class="name-cell">
    <Icon v-if="icon" :name="entry.kind === 'dir' ? 'folder' : 'file'" :class="entry.kind === 'dir' ? 'icon-dir' : 'icon-file'" />
    <RouterLink :to="to" class="name-link"><NameText :text="text" /></RouterLink>
  </span>
</template>
