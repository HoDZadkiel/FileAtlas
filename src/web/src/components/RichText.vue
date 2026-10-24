<script setup lang="ts">
// 把 `反引號` 包住的片段顯示成 <code>；全部以文字插值輸出（不用 v-html）。
import { computed } from 'vue'

const props = defineProps<{ text: string }>()
const parts = computed(() => props.text.split('`').map((t, i) => ({ t, code: i % 2 === 1 })))
</script>

<template>
  <span><template v-for="(p, i) in parts" :key="i"><code v-if="p.code">{{ p.t }}</code><template v-else>{{ p.t }}</template></template></span>
</template>
