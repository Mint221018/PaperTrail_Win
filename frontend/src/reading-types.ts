import type { Paper } from './search-types'

export type ReadingPaper = Paper & { authors?: string | string[]; has_correction?: boolean }
export type Reference = {
  target_source_id: string
  target_paper_id?: string | null
  title?: string
  authors?: string[]
  year?: number
  venue?: string
  doi?: string
  publication_url?: string
}
export type CrossrefReference = { ordinal: number; doi?: string; title?: string; description: string }
type ReferencePage<T> = { total: number | null; items: T[] }
type SourceStatus = { stage: string; state: string; reason?: string }
type Fulltext = { status?: string; pages?: number; version?: string; local_url?: string; pdf_url?: string }
type Publication = { publication_state?: string; download_status?: string; local_url?: string; publication_url?: string }
export type CollectionDraft = { name: string; description: string; question: string; scope: string }

export type PaperDetail = {
  paper: ReadingPaper
  date_quality?: Record<string, string>
  fulltext?: Fulltext
  publication?: Publication
  enrichment_status?: SourceStatus[]
  references: Reference[]
  reference_count: number | null
  references_resolved: number | null
  crossref?: ReferencePage<CrossrefReference>
}
export type PaperAction = 'incoming' | 'outgoing' | 'feedback' | 'enrich'

export interface ReadingContext {
  details: (id: string) => Promise<PaperDetail>
  references: (id: string, offset: number, limit: number) => Promise<ReferencePage<Reference> & { resolved?: number | null }>
  crossref: (id: string, offset: number) => Promise<ReferencePage<CrossrefReference>>
  referenceCaption: (reference: Reference) => string
  referenceProgress: (total: number | null, shown: number, resolved: number | null) => string
  dateCaption: (value?: Record<string, string>) => string
  fulltextCaption: (original: Fulltext, status?: SourceStatus) => string
  publicationLabel: (publication: Publication) => string
  publicationCaption: (publication: Publication, status?: SourceStatus) => string
  stageLabel: (stage: string) => string
  stateLabel: (state: string) => string
  sources: { id: string; name: string; description: string }[]
  role: string | null
  createCollection: (details: CollectionDraft) => Promise<void>
  feedback: (payload: { paper_id: string; kind: string; field: string; note: string; evidence: string }) => Promise<unknown>
  enrich: (id: string, sources: string[]) => Promise<unknown>
  cite: (payload: {
    paper_id: string
    direction: 'incoming' | 'outgoing'
    depth: number
    lookback: number
    year_from?: number
    year_to?: number
    max_nodes: number
    max_edges: number
    crossref: boolean
  }) => Promise<{ job: { id: string | number }; reused?: boolean }>
}
