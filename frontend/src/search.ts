import { createApp } from 'vue'
import 'element-plus/es/components/button/style/css'
import 'element-plus/es/components/checkbox/style/css'
import 'element-plus/es/components/empty/style/css'
import 'element-plus/es/components/drawer/style/css'
import 'element-plus/es/components/tabs/style/css'
import 'element-plus/es/components/option/style/css'
import 'element-plus/es/components/select/style/css'
import SearchWorkbench from './SearchWorkbench.vue'
import type { SearchContext } from './search-types'
import './workbench.css'

/** Mount the search route inside the existing application shell. */
export function mountSearch(host: HTMLElement, context: SearchContext) {
  const app = createApp(SearchWorkbench, { context })
  app.mount(host)
  return () => app.unmount()
}
