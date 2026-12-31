<script setup lang="ts">
// 顯示可複製的 CLI 指令（核准等寫入只能在主機的 CLI 執行，網頁只引導）。複製只用剪貼簿，不送出任何請求。
import { ref } from 'vue'
import { t } from '@/i18n'
import Icon from './Icon.vue'

const props = defineProps<{ command: string; config?: boolean }>() // config：設定或文字，不是在終端機執行的指令
const copied = ref(false)

async function copy(): Promise<void> {
  try {
    await navigator.clipboard.writeText(props.command)
    copied.value = true
    setTimeout(() => (copied.value = false), 1600)
  } catch {
    copied.value = false
  }
}
</script>

<template>
  <div class="cmd" :class="{ config }">
    <span v-if="!config" class="prompt" aria-hidden="true">$</span>
    <code>{{ command }}</code>
    <button type="button" class="btn btn-sm" :aria-label="config ? t('common.copyText') : t('common.copyCommand', { command })" @click="copy">
      <Icon :name="copied ? 'check' : 'copy'" :size="14" />{{ copied ? t('common.copied') : t('common.copy') }}
    </button>
  </div>
</template>
