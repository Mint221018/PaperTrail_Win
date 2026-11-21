import { createApp } from 'vue'
import 'element-plus/es/components/button/style/css'
import 'element-plus/es/components/drawer/style/css'
import 'element-plus/es/components/select/style/css'
import 'element-plus/es/components/option/style/css'
import 'element-plus/es/components/tabs/style/css'
import 'element-plus/es/components/checkbox/style/css'
import ExploreWorkbench from './explore/ExploreWorkbench.vue'
import type { ExploreContext } from './explore/types'
import './workbench.css'
import './explore/explore.css'

export function mountExplore(host: HTMLElement, context: ExploreContext) {
  const app = createApp(ExploreWorkbench, { context })
  app.mount(host)
  return () => app.unmount()
}
