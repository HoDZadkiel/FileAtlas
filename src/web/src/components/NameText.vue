<script setup lang="ts">
// 檔名與路徑：先經過 visible()，再把由右至左的文字各自隔離。只隔離整個路徑的話，裡面的各段與數字仍會互換位置，
// 兩個不同的路徑看起來會一樣。沒有外層元素：放進 .path、.name-link、.entry-title 使用。
import { computed } from 'vue'
import { visible } from '@/utils/visible'

const props = defineProps<{ text: string }>()

const RTL = '[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefe\u{10800}-\u{10fff}\u{1e800}-\u{1efff}]'
/** 連續的由右至左文字；中間的空格、句點、底線、連字號與 ZWNJ／ZWJ 屬於同一段，斜線、數字與拉丁字母不屬於。 */
const RUNS = new RegExp(`(${RTL}(?:(?:${RTL}|[ ._\u200c\u200d-])*${RTL})?)`, 'u')
const parts = computed(() => visible(props.text).split(RUNS)) // 單數項是由右至左的文字
</script>

<template>
  <template v-for="(part, i) in parts" :key="i"><bdi v-if="i % 2" dir="rtl">{{ part }}</bdi><template v-else>{{ part }}</template></template>
</template>
