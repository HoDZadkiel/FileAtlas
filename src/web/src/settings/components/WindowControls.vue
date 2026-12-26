<script setup lang="ts">
// 設定視窗沒有 Windows 標題列（D57）：由頂列拖曳，這裡代替最小化、最大化、關閉。瀏覽器或保留標題列時不顯示。
import { onMounted, ref } from 'vue'
import { t } from '@/i18n'
import Icon, { type IconName } from '@/components/Icon.vue'
import { api } from '../api'

const BUTTONS: { action: string; label: string; icon: IconName }[] = [
  { action: 'minimize', label: 'app.window.minimize', icon: 'minus' },
  { action: 'maximize', label: 'app.window.maximize', icon: 'square' },
  { action: 'close', label: 'app.window.close', icon: 'x' },
]
const shown = ref(false)

onMounted(async () => {
  try {
    shown.value = (await api.get<{ controls: boolean }>('/window')).controls
  } catch {
    return // 連結已失效：頁面本身會說明原因，視窗仍可用 Alt+F4 關閉
  }
  document.documentElement.classList.toggle('own-title-bar', shown.value)
})
</script>

<template>
  <div v-if="shown" class="window-controls" role="group" :aria-label="t('app.window.label')">
    <button v-for="b in BUTTONS" :key="b.action" type="button" :class="['btn btn-ghost btn-icon', b.action]" :aria-label="t(b.label)" :title="t(b.label)" @click="api.post('/window', undefined, { action: b.action })">
      <Icon :name="b.icon" :size="16" />
    </button>
  </div>
</template>
