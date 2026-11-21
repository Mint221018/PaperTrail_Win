import type { ReadingContext } from './reading-types'

export type Filter = 'q' | 'year_from' | 'year_to' | 'venue' | 'topic' | 'ccf' | 'field' | 'sort' | 'match' | 'backend'
export type Filters = Record<Filter, string>
export type Option = [value: string, label: string, disabled?: boolean]
export type Fragment = { text: string; match?: boolean }

export type Paper = {
  paper_id: string
  title?: string
  abstract?: string
  year?: number
  venue?: string
  source_record_id?: string
  signals?: { ccf?: { edition?: string; source_url?: string } }
  search_match?: {
    mode?: string
    reason?: string
    title?: Fragment[]
    excerpt?: Fragment[]
    authors?: Fragment[]
  }
}

export type Badge = { text: string; kind: string; reason: string; href?: string; detailOnly?: boolean }
type Facet = { value: string; label?: string; count: number }
type Collection = { id: number; name: string; active_branch_name?: string }

export interface SearchContext {
  filters: Filters
  options: Record<Exclude<Filter, 'q' | 'venue'>, Option[]>
  result: {
    items: Paper[]
    total: number
    offset: number
    engine: string
    index_status?: { ready: boolean }
    result_backend: string
    facets: Facet[]
    matched_facets?: Partial<Record<'year' | 'topic' | 'ccf', Facet[]>>
    search_method?: string
    query_expansion?: { term: string; alternatives: string[][] }[]
  }
  navigate: (changes: Partial<Filters> & { offset?: number }) => void
  paginate: (offset: number, jump?: boolean) => void
  backendNotice: string
  sortLabel: string
  topicLabel: (topic: string) => string
  paperBadges: (paper: Paper) => Badge[]
  attachSuggestions: (input: HTMLInputElement, kind: string, id: string, backend: () => string) => HTMLElement
  reading: ReadingContext
  collections: Collection[]
  targetId: string
  selection: string[]
  setSelection: (ids: string[]) => void
  setTarget: (id: string) => void
  openTarget: () => void
  save: (ids: string[], targetId: string) => Promise<void>
}
