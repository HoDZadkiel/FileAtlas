<script setup lang="ts">
import type { Label } from '@/utils/labels'
import Icon, { type IconName } from './Icon.vue'

defineProps<{ label: Label; icon?: IconName; size?: 'md' | 'lg' }>()
</script>

<template>
  <span class="chip" :class="[`tone-${label.tone}`, { 'chip-lg': size === 'lg' }]">
    <Icon v-if="icon" :name="icon" :size="13" />
    <span v-else class="dot" aria-hidden="true"></span>
    {{ label.text }}
  </span>
</template>
