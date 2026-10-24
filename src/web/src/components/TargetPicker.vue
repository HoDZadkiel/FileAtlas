<script setup lang="ts">
import { computed } from 'vue'
import { useSession } from '@/composables/useSession'
import { formatBytes, formatNumber, formatRelative } from '@/utils/format'
import { label, SCAN_STATUS } from '@/utils/labels'
import StatusChip from './StatusChip.vue'

const emit = defineEmits<{ change: [name: string] }>()
const { state, current } = useSession()

const value = computed({
  get: () => state.target ?? '',
  set: (v: string) => emit('change', v),
})
</script>

<template>
  <div class="target-picker">
    <label class="label" for="target-select">TARGET</label>
    <select id="target-select" v-model="value" class="select select-sm" :disabled="state.targets.length < 2">
      <option v-for="t in state.targets" :key="t.name" :value="t.name">{{ t.name }}</option>
    </select>
    <template v-if="current">
      <div class="stats">
        <span>{{ formatNumber(current.files) }} 檔</span>
        <span>{{ formatNumber(current.dirs) }} 夾</span>
        <span>{{ formatBytes(current.size) }}</span>
      </div>
      <div v-if="current.last_scan" class="row">
        <StatusChip :label="label(SCAN_STATUS, current.last_scan.status)" />
        <span class="xs faint">{{ formatRelative(current.last_scan.finished) }}</span>
      </div>
      <div v-if="current.root" class="root" :title="current.root">{{ current.root }}</div>
    </template>
  </div>
</template>
