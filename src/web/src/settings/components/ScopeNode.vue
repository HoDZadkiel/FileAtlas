<script setup lang="ts">
// 白名單目錄樹的一層（D39）：讀索引中的子資料夾，展開時才載入。勾選的資料夾含底下全部，
// 所以上層已勾選時子資料夾顯示為已涵蓋、不能個別取消。
import { ref } from 'vue'
import Icon from '@/components/Icon.vue'
import NameText from '@/components/NameText.vue'
import { t } from '@/i18n'
import { formatBytes } from '@/utils/format'
import { visible } from '@/utils/visible'
import { api, type DirItem } from '../api'

defineOptions({ name: 'ScopeNode' })

const props = defineProps<{ target: string; path: string; selected: string[]; covered: boolean }>()
const emit = defineEmits<{ toggle: [path: string] }>()

const items = ref<DirItem[] | null>(null)
const error = ref<string | null>(null)
const open = ref<Record<string, boolean>>({})

async function load(): Promise<void> {
  error.value = null
  try {
    items.value = (await api.get<{ items: DirItem[] }>(`/targets/${encodeURIComponent(props.target)}/dirs`, { path: props.path })).items
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  }
}
load()

const isSelected = (p: string) => props.selected.includes(p)
</script>

<template>
  <p v-if="error" class="small err-text" role="alert">{{ error }}</p>
  <p v-else-if="items === null" class="small muted" role="status">{{ t('common.loading') }}</p>
  <p v-else-if="!items.length && !path" class="small muted">{{ t('app.scope.empty') }}</p>
  <ul v-else class="scope-tree">
    <li v-for="d in items" :key="d.path">
      <div class="scope-row">
        <button
          v-if="d.has_dirs"
          type="button"
          class="btn btn-ghost btn-icon btn-sm"
          :aria-label="t(open[d.path] ? 'app.scope.collapse' : 'app.scope.expand', { name: visible(d.name) })"
          :aria-expanded="!!open[d.path]"
          @click="open[d.path] = !open[d.path]"
        >
          <Icon :name="open[d.path] ? 'chevronDown' : 'chevronRight'" :size="14" />
        </button>
        <span v-else class="scope-spacer" aria-hidden="true"></span>
        <label class="scope-label">
          <input type="checkbox" :checked="covered || isSelected(d.path)" :disabled="covered" @change="emit('toggle', d.path)" />
          <Icon name="folder" :size="14" />
          <span class="path"><NameText :text="d.name" /></span>
        </label>
        <span class="xs muted nowrap">{{ t('common.files', { count: d.files }) }} · {{ formatBytes(d.size) }}</span>
      </div>
      <ScopeNode
        v-if="open[d.path]"
        :target="target"
        :path="d.path"
        :selected="selected"
        :covered="covered || isSelected(d.path)"
        @toggle="(p: string) => emit('toggle', p)"
      />
    </li>
  </ul>
</template>
