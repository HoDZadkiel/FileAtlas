<script setup lang="ts">
// 線條圖示（24×24、stroke），路徑寫在程式內：不載入外部圖示字型或 CDN。
import { computed } from 'vue'

const PATHS = {
  book: ['M4 5a2 2 0 012-2h14v15H6a2 2 0 00-2 2z', 'M4 20a1 1 0 001 1h15v-3', 'M8 7h8', 'M8 11h6'],
  sliders: ['M4 7h9', 'M19 7h1', 'M16 10a3 3 0 100-6 3 3 0 000 6z', 'M4 17h1', 'M11 17h9', 'M8 20a3 3 0 100-6 3 3 0 000 6z'],
  folder: ['M3 7.5A2.5 2.5 0 015.5 5H9l2 2h7.5A2.5 2.5 0 0121 9.5v7a2.5 2.5 0 01-2.5 2.5h-13A2.5 2.5 0 013 16.5z'],
  file: ['M14 3H7a2 2 0 00-2 2v14a2 2 0 002 2h10a2 2 0 002-2V8z', 'M14 3v5h5'],
  search: ['M11 18a7 7 0 100-14 7 7 0 000 14z', 'M20 20l-4-4'],
  copy: ['M9 9h10v10H9z', 'M5 15V5h10'],
  layers: ['M12 3l9 5-9 5-9-5z', 'M3 13l9 5 9-5'],
  history: ['M3 12a9 9 0 109-9 9 9 0 00-6.4 2.6L3 8', 'M3 3v5h5', 'M12 7v5l3 2'],
  chart: ['M4 20V10', 'M10 20V4', 'M16 20v-7', 'M22 20H2'],
  plan: ['M9 4h6v3H9z', 'M15 5h2a2 2 0 012 2v12a2 2 0 01-2 2H7a2 2 0 01-2-2V7a2 2 0 012-2h2', 'M9 12h6', 'M9 16h4'],
  logout: ['M15 4h3a2 2 0 012 2v12a2 2 0 01-2 2h-3', 'M10 17l-5-5 5-5', 'M5 12h11'],
  menu: ['M4 6h16', 'M4 12h16', 'M4 18h16'],
  x: ['M6 6l12 12', 'M18 6L6 18'],
  minus: ['M5 12h14'],
  square: ['M6 6h12v12H6z'],
  chevronRight: ['M9 6l6 6-6 6'],
  chevronLeft: ['M15 6l-6 6 6 6'],
  chevronDown: ['M6 9l6 6 6-6'],
  lock: ['M6 11h12v9H6z', 'M8 11V8a4 4 0 018 0v3'],
  cloud: ['M7 18a4 4 0 01-.5-8A6 6 0 0118 9a4.5 4.5 0 01-.5 9z'],
  refresh: ['M20 11a8 8 0 00-14.3-4.9L4 8', 'M4 4v4h4', 'M4 13a8 8 0 0014.3 4.9L20 16', 'M20 20v-4h-4'],
  alert: ['M12 4l9 16H3z', 'M12 10v4', 'M12 17.5v.01'],
  check: ['M5 12l5 5 9-10'],
  eyeOff: ['M3 3l18 18', 'M10.6 6.1A9.8 9.8 0 0112 6c5 0 9 6 9 6a16 16 0 01-2.6 3.2', 'M6.6 6.6C4.3 8.1 3 12 3 12s4 6 9 6a9 9 0 004.2-1', 'M9.9 9.9a3 3 0 004.2 4.2'],
  shield: ['M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z', 'M9 12l2 2 4-4'],
  arrowRight: ['M5 12h14', 'M13 6l6 6-6 6'],
  database: ['M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z', 'M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6', 'M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3'],
  terminal: ['M4 5h16v14H4z', 'M8 10l2 2-2 2', 'M12 14h4'],
  info: ['M12 21a9 9 0 100-18 9 9 0 000 18z', 'M12 11v5', 'M12 8v.01'],
  inbox: ['M3 13l3-8h12l3 8', 'M3 13v6h18v-6', 'M3 13h5l1 2h6l1-2h5'],
  clock: ['M12 21a9 9 0 100-18 9 9 0 000 18z', 'M12 7v5l3 2'],
  hardDrive: ['M3 13l2.5-7h13L21 13', 'M3 13v5h18v-5z', 'M7 15.5h.01', 'M11 15.5h.01'],
  tag: ['M3 12V4h8l10 10-8 8z', 'M7.5 8.5h.01'],
  calendar: ['M4 6h16v15H4z', 'M4 10h16', 'M8 3v4', 'M16 3v4'],
  filter: ['M4 5h16l-6 8v6l-4-2v-4z'],
  hash: ['M5 9h14', 'M5 15h14', 'M10 4L8 20', 'M16 4l-2 16'],
  user: ['M12 12a4 4 0 100-8 4 4 0 000 8z', 'M4 21a8 8 0 0116 0'],
  sparkle: ['M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z'],
} as const

export type IconName = keyof typeof PATHS

const props = withDefaults(defineProps<{ name: IconName; size?: number; strokeWidth?: number }>(), {
  size: 18,
  strokeWidth: 1.8,
})

const paths = computed(() => PATHS[props.name])
</script>

<template>
  <svg
    class="icon"
    :width="size"
    :height="size"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    :stroke-width="strokeWidth"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"
  >
    <path v-for="d in paths" :key="d" :d="d" />
  </svg>
</template>
