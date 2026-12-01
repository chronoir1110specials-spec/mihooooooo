import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath } from 'node:url'
export default defineConfig({
  root: fileURLToPath(new URL('./ui', import.meta.url)),
  plugins: [vue()],
  build: {
    outDir: '../dist',
    emptyOutDir: true,
    rollupOptions: {
      input: {
        console: fileURLToPath(new URL('./ui/index.html', import.meta.url)),
        portal: fileURLToPath(new URL('./ui/portal.html', import.meta.url)),
      },
    },
  },
})
