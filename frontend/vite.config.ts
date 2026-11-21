import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig(({ mode }) => {
  const map3d = mode === 'map-3d'
  const explore = mode === 'explore'
  const collections = mode === 'collections'
  const folder = collections ? 'collection-workbench' : explore || map3d ? 'explore-workbench' : 'search-workbench'
  const name = collections ? 'collections' : map3d ? 'map-3d' : explore ? 'explore' : 'workbench'
  return {
    plugins: [vue()],
    publicDir: false,
    // Python serves this directly to the browser.
    define: { 'process.env.NODE_ENV': JSON.stringify('production') },
    build: {
      outDir: '../src/papertrail/static/' + folder,
      emptyOutDir: false,
      license: map3d ? { fileName: 'MAP-3D-LICENSES.md' } : explore ? { fileName: 'LICENSES.md' } : false,
      lib: {
        entry: collections ? 'src/collections.ts' : map3d ? 'src/explore/map-3d.ts' : explore ? 'src/explore.ts' : 'src/search.ts',
        formats: ['es'],
        fileName: () => name + '.js',
        cssFileName: name,
      },
    },
  }
})
