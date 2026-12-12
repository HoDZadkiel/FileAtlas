<script setup lang="ts">
import Icon from './Icon.vue'

defineProps<{ message: string }>()
defineEmits<{ retry: [] }>()
</script>

<template>
  <div class="card">
    <div class="empty">
      <span class="empty-icon"><Icon name="alert" :size="22" /></span>
      <p class="empty-title">無法載入</p>
      <p class="empty-text" role="alert">{{ message }}</p>
      <button type="button" class="btn btn-secondary btn-sm" @click="$emit('retry')">
        <Icon name="refresh" :size="14" /> 重試
      </button>
    </div>
  </div>
</template>
