<script setup lang="ts">
// 切換介面語言。語言名稱用各語言自己的寫法，看不懂目前語言的人也找得到。
import { ref } from 'vue'
import { currentLanguage, languages, setLanguage, t } from '@/i18n'

const props = defineProps<{ save: (lang: string) => unknown; id: string }>()
const error = ref<string | null>(null)

async function change(e: Event): Promise<void> {
  const el = e.target as HTMLSelectElement
  error.value = null
  try {
    await setLanguage(el.value)
    await props.save(currentLanguage())
  } catch (err) {
    el.value = currentLanguage()
    error.value = err instanceof Error ? err.message : String(err)
  }
}
</script>

<template>
  <select :id="id" class="select select-sm language-select" :value="currentLanguage()" :aria-label="t('common.language')" @change="change">
    <option v-for="(l, code) in languages" :key="code" :value="code" :lang="code">{{ l.name }}</option>
  </select>
  <span v-if="error" class="small" role="alert">{{ error }}</span>
</template>
