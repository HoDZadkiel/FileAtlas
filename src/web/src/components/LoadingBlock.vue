<script setup lang="ts">
import { t } from '@/i18n'

withDefaults(defineProps<{ rows?: number }>(), { rows: 6 })
const widths = ['92%', '78%', '85%', '64%', '88%', '72%', '80%', '58%']
</script>

<template>
  <div class="card" aria-busy="true">
    <div class="loading-rows">
      <span class="sr-only" role="status">{{ t('common.loading') }}</span>
      <div v-for="i in rows" :key="i" class="skeleton skeleton-line" :style="{ width: widths[i % widths.length] }"></div>
    </div>
  </div>
</template>
