<script setup lang="ts" generic="T">
// 通用表格：欄位定義 + 每欄的 scoped slot（#cell-<key>）。手機寬度轉為卡片列（data-label）。
export interface Column {
  key: string
  label: string
  num?: boolean
  primary?: boolean
  class?: string
  hideMobile?: boolean
}

defineProps<{
  columns: Column[]
  rows: T[]
  rowKey: (row: T, index: number) => string | number
  rowClass?: (row: T) => string | undefined
  caption?: string
}>()
</script>

<template>
  <div class="table-wrap">
    <table class="table responsive">
      <caption v-if="caption" class="sr-only">{{ caption }}</caption>
      <thead>
        <tr>
          <th v-for="c in columns" :key="c.key" scope="col" :class="[c.class, { num: c.num }]">{{ c.label }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, i) in rows" :key="rowKey(row, i)" :class="rowClass?.(row)">
          <td
            v-for="c in columns"
            :key="c.key"
            :data-label="c.label === '#' ? undefined : c.label"
            :class="[c.class, { num: c.num, primary: c.primary, 'hide-mobile': c.hideMobile }]"
          >
            <slot :name="`cell-${c.key}`" :row="row" :index="i">{{ (row as Record<string, unknown>)[c.key] ?? '—' }}</slot>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
