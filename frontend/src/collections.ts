import { createApp } from 'vue'
import AdmissionsWorkbench from './activity/AdmissionsWorkbench.vue'
import CitationJobsWorkbench from './activity/CitationJobsWorkbench.vue'
import type { AdmissionContext, CitationContext } from './activity/types'
import 'element-plus/es/components/button/style/css'
import 'element-plus/es/components/checkbox/style/css'
import 'element-plus/es/components/drawer/style/css'
import 'element-plus/es/components/dropdown/style/css'
import 'element-plus/es/components/dropdown-item/style/css'
import 'element-plus/es/components/dropdown-menu/style/css'
import 'element-plus/es/components/empty/style/css'
import 'element-plus/es/components/select/style/css'
import 'element-plus/es/components/option/style/css'
import 'element-plus/es/components/tabs/style/css'
import PersonalCollections from './collections/PersonalCollections.vue'
import SystemCollection from './collections/SystemCollection.vue'
import CollectionWorkspace from './collections/CollectionWorkspace.vue'
import type { PersonalContext, SystemContext, WorkspaceContext } from './collections/types'
import CitationGraphWorkbench from './graph/CitationGraphWorkbench.vue'
import AdminWorkbench from './admin/AdminWorkbench.vue'
import AccountWorkbench from './account/AccountWorkbench.vue'
import type { AdminContext } from './admin/types'
import './workbench.css'
import './collections/collections.css'
import './collections/workspace.css'
import './activity/activity.css'
import './graph/citation-graph.css'
import './admin/admin.css'
import './account/account.css'

export function mountPersonalCollections(host: HTMLElement, context: PersonalContext) {
  const app = createApp(PersonalCollections, { context })
  app.mount(host)
  return () => app.unmount()
}

export function mountSystemCollection(host: HTMLElement, context: SystemContext) {
  const app = createApp(SystemCollection, { context })
  app.mount(host)
  return () => app.unmount()
}

export function mountCollectionWorkspace(host: HTMLElement, context: WorkspaceContext) {
  const app = createApp(CollectionWorkspace, { context })
  app.mount(host)
  return () => app.unmount()
}

export function mountAdmissions(host: HTMLElement, context: AdmissionContext) {
  const app = createApp(AdmissionsWorkbench, { context })
  app.mount(host)
  return () => app.unmount()
}

export function mountCitationJobs(host: HTMLElement, context: CitationContext) {
  const app = createApp(CitationJobsWorkbench, { context })
  app.mount(host)
  return () => app.unmount()
}

export function mountCitationGraph(host: HTMLElement, context: InstanceType<typeof CitationGraphWorkbench>['$props']['context']) {
  const app = createApp(CitationGraphWorkbench, { context })
  app.mount(host)
  return () => app.unmount()
}

export function mountAdminWorkbench(host: HTMLElement, context: AdminContext) {
  const app = createApp(AdminWorkbench, { context })
  app.mount(host)
  return () => app.unmount()
}

export function mountAccountWorkbench(host: HTMLElement, context: InstanceType<typeof AccountWorkbench>['$props']['context']) {
  const app = createApp(AccountWorkbench, { context })
  app.mount(host)
  return () => app.unmount()
}
