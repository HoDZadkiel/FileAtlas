// 本機設定 App（M15b，D43）的建置：與唯讀網頁共用原始碼，產物另外放在 src/fileatlas/app/static
// （由 `fileatlas app` 的本機管理端點提供，不經 /ui）。安全設定與 vite.config.ts 相同。
import { fileURLToPath, URL } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

export default defineConfig({
  base: './',
  plugins: [vue()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  build: {
    outDir: '../fileatlas/app/static',
    emptyOutDir: true,
    assetsInlineLimit: 0, // 不產生 data: 內嵌（CSP 只允許同源）
    modulePreload: { polyfill: false }, // 不注入 inline script
    sourcemap: false,
    target: 'es2022',
    cssCodeSplit: false,
    rollupOptions: {
      input: fileURLToPath(new URL('./app.html', import.meta.url)),
      output: {
        entryFileNames: 'assets/[name]-[hash].js',
        chunkFileNames: 'assets/[name]-[hash].js',
        assetFileNames: 'assets/[name]-[hash][extname]',
      },
    },
  },
})
