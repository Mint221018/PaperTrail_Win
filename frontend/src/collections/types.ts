import type { Badge, Paper } from '../search-types'
import type { CollectionDraft, ReadingContext } from '../reading-types'

export type Scope = Record<string, string>

export type Collection = {
  id: number
  name: string
  paper_count: number
  active_branch_name?: string
  description?: string
  question?: string
  scope?: string
  revision: number
  active_branch_id: string
  branch_generation: number
}

export type Deletion = {
  id: number
  name: string
  paper_count: number
  branch_count: number
  history_count: number
  preview_token: string
}

export type TopicPaper = Paper & { analysis_month?: string; analysis_year?: number }
export type SystemPage = {
  series: { id: string; name: string }
  job: {
    id: string
    params: { year_from: number; year_to: number; sample_size?: number }
    manifest?: { frozen_member_years?: boolean; selected_count?: number }
  }
  topic: { label: string; summary?: string; keywords: string[] }
  topic_no: number
  month_from?: string
  month_to?: string
  months?: number
  stats_run?: string
  year_from: number
  year_to: number
  total: number
  items: TopicPaper[]
  offset: number
  limit: number
}

export type SystemContext = {
  signedIn: boolean
  initialWindow: Scope
  back: string
  read: (filters: Scope, offset: number) => Promise<SystemPage>
  range: (job: SystemPage['job']) => string
  window: (page: SystemPage) => string
  choices: () => Promise<{ items: Collection[] }>
  adopter: () => (page: SystemPage, selected: string[] | null, collection: Collection | undefined, name: string) => Promise<void>
  reading: ReadingContext
}
export type PersonalContext = {
  allowed: boolean
  items: Collection[]
  create: (draft: CollectionDraft) => Promise<void>
  previewDeletion: (id: number) => Promise<Deletion>
  remove: (preview: Deletion) => Promise<void>
}

export type WorkspaceTab = 'papers' | 'graph' | 'history'
export type WorkspacePaper = Paper & { entry_reason?: string }
export type WorkspacePage = {
  collection: Collection
  items: WorkspacePaper[]
  total: number
  offset: number
  limit: number
}
export type WorkspaceContext = {
  collection: Collection
  tab: WorkspaceTab
  href: (tab: WorkspaceTab, offset?: number) => string
  papers?: WorkspacePage
  panel?: HTMLElement
  reading: ReadingContext
  decorate: (paper: WorkspacePaper) => { badges: Badge[]; version: string }
  actions: {
    editProfile: () => void
    branches: () => void
    merge: () => void
    export: () => void
    references: () => void
    delete: () => void
    saveHistory: () => void
    pending: () => void
    signals: (paper: WorkspacePaper) => void
    editEntry: (paper: WorkspacePaper) => void
    removeEntry: (paper: WorkspacePaper) => void
  }
}
