<script setup lang="ts">
// cursor 式分頁：只能「載入更多」，沒有總頁數與跳頁。
import { t } from '@/i18n'

defineProps<{ loading: boolean; hasMore: boolean; shown?: number; total?: number | null }>()
defineEmits<{ more: [] }>()
</script>

<template>
  <div v-if="hasMore || (total != null && shown != null)" class="load-more">
    <button v-if="hasMore" type="button" class="btn btn-secondary" :disabled="loading" @click="$emit('more')">
      <span v-if="loading" class="spinner" aria-hidden="true"></span>
      {{ loading ? t('common.loading') : t('common.loadMore') }}
    </button>
    <p v-else-if="total != null && shown != null && shown > 0" class="xs muted">{{ t('common.allShown', { count: shown }) }}</p>
  </div>
</template>
