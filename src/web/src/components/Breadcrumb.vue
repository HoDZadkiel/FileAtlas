<script setup lang="ts">
import { t } from '@/i18n'
import { computed } from 'vue'
import Icon from './Icon.vue'
import NameText from './NameText.vue'

const props = defineProps<{ root: string; path: string; map?: boolean }>()
// 容量圖切換資料夾時要留在容量圖
const view = computed(() => (props.map ? { view: 'map' } : {}))

const segs = computed(() => {
  const parts = props.path ? props.path.split('/') : []
  return parts.map((name, i) => ({ name, path: parts.slice(0, i + 1).join('/') }))
})
</script>

<template>
  <nav class="crumbs" :aria-label="t('ui.col.path')">
    <RouterLink :to="{ name: 'browse', query: view }" :aria-current="segs.length ? undefined : 'page'">
      <Icon name="hardDrive" :size="15" />{{ root }}
    </RouterLink>
    <template v-for="(s, i) in segs" :key="s.path">
      <span class="sep" aria-hidden="true"><Icon name="chevronRight" :size="14" /></span>
      <RouterLink :to="{ name: 'browse', query: { path: s.path, ...view } }" :aria-current="i === segs.length - 1 ? 'page' : undefined"><span><NameText :text="s.name" /></span></RouterLink>
    </template>
  </nav>
</template>
