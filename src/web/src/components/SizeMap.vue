<script setup lang="ts">
// 容量圖：方塊面積代表大小，資料夾可以點進去。名稱一律是後端給的（masked 時即為假名）。
// 太小而沒有文字的方塊，完整名稱在下方說明列；同一頁的清單有相同的資料。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { TreeNode } from '@/api/types'
import { t } from '@/i18n'
import { formatBytes, formatShare } from '@/utils/format'
import { treemap } from '@/utils/treemap'
import { visible } from '@/utils/visible'

const props = defineProps<{ node: TreeNode }>()

interface Tile {
  key: string
  kind: 'dir' | 'file' | 'rest'
  name: string
  path: string
  size: number
}

const box = ref<HTMLElement | null>(null)
const width = ref(0)
const height = computed(() => (width.value < 430 ? 300 : 380))
const current = ref('')
let observer: ResizeObserver | null = null

onMounted(() => {
  const el = box.value as HTMLElement
  width.value = el.clientWidth
  observer = new ResizeObserver(() => (width.value = el.clientWidth))
  observer.observe(el)
})
onBeforeUnmount(() => observer?.disconnect())
watch(() => props.node, () => (current.value = ''))

const tiles = computed<Tile[]>(() => {
  const out: Tile[] = (props.node.children ?? []).map((k) => ({
    key: String(k.id),
    kind: k.kind === 'dir' ? 'dir' : 'file',
    name: visible(k.name) + (k.kind === 'dir' ? '/' : ''),
    path: k.path,
    size: k.size ?? 0,
  }))
  const more = props.node.more
  if (more) out.push({ key: 'rest', kind: 'rest', name: t('ui.browse.map.rest', { count: more.count }), path: '', size: more.size })
  return out
})

const rects = computed(() =>
  treemap(tiles.value, (x) => x.size, width.value, height.value).map((r) => ({
    ...r,
    // 窄的方塊放不下占比，只寫大小（完整內容在說明列與清單）
    detail: r.w > 116 ? `${formatBytes(r.item.size)} · ${formatShare(r.item.size, props.node.size)}` : formatBytes(r.item.size),
    text: t('ui.browse.map.tile', { name: r.item.name, size: formatBytes(r.item.size), share: formatShare(r.item.size, props.node.size) }),
    labelled: r.w > 72 && r.h > 52,
    style: { left: `${r.x}px`, top: `${r.y}px`, width: `${r.w}px`, height: `${r.h}px` },
  })),
)
const empty = computed(() => !tiles.value.some((x) => x.size > 0))
</script>

<template>
  <div class="size-map">
    <div class="size-map-legend">
      <span><i class="dir"></i>{{ t('ui.browse.map.dir') }}</span>
      <span><i class="file"></i>{{ t('ui.browse.files') }}</span>
      <span v-if="node.more"><i class="rest"></i>{{ t('ui.browse.map.restLegend') }}</span>
    </div>
    <p v-if="empty" class="muted small">{{ t('ui.browse.map.noSize') }}</p>
    <div v-show="!empty" ref="box" class="size-map-box" role="group" :aria-label="t('ui.browse.map.label')" :style="{ height: `${height}px` }">
      <template v-for="r in rects" :key="r.item.key">
        <RouterLink
          v-if="r.item.kind === 'dir'" class="tile dir" :style="r.style" :aria-label="r.text"
          :to="{ name: 'browse', query: { path: r.item.path, view: 'map' } }" @mouseenter="current = r.text" @focus="current = r.text"
        >
          <span v-if="r.labelled" class="tile-text"><b>{{ r.item.name }}</b><small>{{ r.detail }}</small></span>
        </RouterLink>
        <div v-else class="tile" :class="r.item.kind" role="img" :style="r.style" :aria-label="r.text" @mouseenter="current = r.text">
          <span v-if="r.labelled" class="tile-text"><b>{{ r.item.name }}</b><small>{{ r.detail }}</small></span>
        </div>
      </template>
    </div>
    <p v-if="!empty" class="size-map-info">{{ current || t('ui.browse.map.hint') }}</p>
    <p class="xs muted">{{ t('ui.browse.map.note') }}</p>
  </div>
</template>
