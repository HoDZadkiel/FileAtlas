<script setup lang="ts">
// 開關：狀態只由 on 決定，操作失敗時不會停在錯的位置，所以用 role="switch" 的按鈕而不是核取方塊。
import { t } from '@/i18n'

defineProps<{ on: boolean; label: string; disabled?: boolean }>()
defineEmits<{ toggle: [on: boolean] }>()
</script>

<template>
  <button type="button" class="switch" role="switch" :aria-checked="on" :aria-label="label" :disabled="disabled" @click="$emit('toggle', !on)">
    <span class="switch-track"><span class="switch-thumb" /></span>
    <span aria-hidden="true">{{ t(on ? 'app.service.on' : 'app.service.off') }}</span>
  </button>
</template>
