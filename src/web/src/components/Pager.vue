<script setup lang="ts">
// cursor 式分頁：只能「載入更多」，沒有總頁數與跳頁。
defineProps<{ loading: boolean; hasMore: boolean; shown?: number; total?: number | null }>()
defineEmits<{ more: [] }>()
</script>

<template>
  <div v-if="hasMore || (total != null && shown != null)" class="load-more">
    <button v-if="hasMore" type="button" class="btn btn-secondary" :disabled="loading" @click="$emit('more')">
      <span v-if="loading" class="spinner" aria-hidden="true"></span>
      {{ loading ? '載入中…' : '載入更多' }}
    </button>
    <p v-else-if="total != null && shown != null && shown > 0" class="xs muted">已顯示全部 {{ shown.toLocaleString('zh-TW') }} 筆</p>
  </div>
</template>
