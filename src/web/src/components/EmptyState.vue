<script setup lang="ts">
import Icon, { type IconName } from './Icon.vue'

withDefaults(defineProps<{ title: string; text?: string; icon?: IconName }>(), { icon: 'inbox', text: undefined })
</script>

<template>
  <div class="empty">
    <span class="empty-icon"><Icon :name="icon" :size="22" /></span>
    <p class="empty-title">{{ title }}</p>
    <p v-if="text" class="empty-text">{{ text }}</p>
    <slot />
  </div>
</template>
