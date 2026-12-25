// FileAtlas 唯讀網頁（M9，D31）。產物 commit 到 src/fileatlas/ui/static，安裝與執行都不需要 Node。
import { fileURLToPath, URL } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

const backend = process.env.FILEATLAS_DEV_BACKEND ?? 'http://127.0.0.1:8765'

export default defineConfig(({ command }) => ({
  // 建置用相對路徑（放在反向代理的子路徑下也能用）；dev server 掛在 /ui/，與正式環境的 cookie 路徑一致
  base: command === 'build' ? './' : '/ui/',
  plugins: [vue()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  build: {
    outDir: '../fileatlas/ui/static',
    emptyOutDir: true,
    assetsInlineLimit: 0, // 不產生 data: 內嵌（CSP 只允許同源）
    modulePreload: { polyfill: false }, // 不注入 inline script
    sourcemap: false,
    target: 'es2022',
    cssCodeSplit: false,
    rollupOptions: {
      output: {
        entryFileNames: 'assets/[name]-[hash].js',
        chunkFileNames: 'assets/[name]-[hash].js',
        assetFileNames: 'assets/[name]-[hash][extname]',
      },
    },
  },
  server: {
    // `npm run dev` 時開 http://localhost:5173/ui/，API 轉給本機的 `fileatlas serve`
    proxy: { '/ui/api': { target: backend, changeOrigin: false }, '/ui/locales': { target: backend, changeOrigin: false } },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./vitest.setup.ts'],
    include: ['src/**/*.test.ts'],
  },
}))
