<script setup lang="ts">
// 這份資料是什麼時候的、有沒有漏掉更新（D62）。文字依後端給的 codes 決定，不自己推算是否過期。
import { computed } from 'vue'
import type { IndexInfo } from '@/api/types'
import { t } from '@/i18n'
import { formatTime } from '@/utils/format'
import Icon from './Icon.vue'

const props = defineProps<{ index: IndexInfo | null | undefined }>()

const KNOWN = ['never_scanned', 'first_scan_running', 'scan_failed', 'overdue', 'deletions_pending', 'scan_running', 'path_unread', 'content_pending']
const PASSING = ['first_scan_running', 'scan_running', 'content_pending'] // 會自己好的狀況，不用警告色
const RESCAN = ['never_scanned', 'scan_failed', 'overdue']

const codes = computed(() => (props.index?.codes ?? []).filter((c) => KNOWN.includes(c)))
const lines = computed(() => {
  const time = props.index?.as_of
  const out = codes.value
    .filter((c) => c !== 'never_scanned' || !codes.value.includes('scan_failed'))
    .map((c) => (c === 'scan_failed' && !time ? t('common.index.scan_failed_first') : t(`common.index.${c}`, { time: formatTime(time) })))
  return codes.value.some((c) => RESCAN.includes(c)) ? [...out, t('common.index.rescan')] : out
})
const calm = computed(() => codes.value.every((c) => PASSING.includes(c)))
</script>

<template>
  <div v-if="lines.length" class="alert" :class="calm ? 'alert-info' : 'alert-warning'" role="status">
    <Icon :name="calm ? 'clock' : 'alert'" :size="16" />
    <div class="stack-sm"><span v-for="line in lines" :key="line">{{ line }}</span></div>
  </div>
</template>
