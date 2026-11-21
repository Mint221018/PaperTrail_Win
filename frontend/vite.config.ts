import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  publicDir: false,
  // Vite library mode preserves process.env by default; Python serves this directly to the browser.
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  build: {
    outDir: '../src/papertrail/static/search-workbench',
    emptyOutDir: false,
    lib: {
      entry: 'src/search.ts',
      formats: ['es'],
      fileName: () => 'workbench.js',
      cssFileName: 'workbench',
    },
  },
})
