<script setup lang="ts">
// 載入失敗：可重試。missing（404）時重試沒有用，改給返回連結（預設 slot）。
import { t } from '@/i18n'
import Icon from './Icon.vue'

// heading：頁面沒有自己的 h1 時，由標題擔任
defineProps<{ message: string; missing?: boolean; heading?: boolean }>()
defineEmits<{ retry: [] }>()
</script>

<template>
  <div class="card">
    <div class="empty">
      <span class="empty-icon"><Icon :name="missing ? 'search' : 'alert'" :size="22" /></span>
      <component :is="heading ? 'h1' : 'p'" class="empty-title">{{ missing ? t('common.notFound') : t('common.loadFailed') }}</component>
      <p class="empty-text" role="alert">{{ message.startsWith('HTTP 422') ? t('common.badId') : message }}</p>
      <slot v-if="missing" />
      <button v-else type="button" class="btn btn-secondary btn-sm" @click="$emit('retry')">
        <Icon name="refresh" :size="14" /> {{ t('common.retry') }}
      </button>
    </div>
  </div>
</template>
