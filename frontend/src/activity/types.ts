export type Admission = {
  id: string
  title: string
  state: string
  source_id: string
  paper_id?: string
  message?: string
  decision?: string
  note?: string
  applicants?: { username: string; note?: string }[]
  history: { action: string; reason: string; created: number }[]
  next_run?: number
  updated: number
}

export type Job = {
  id: string
  label: string
  owner: string
  state: string
  collection_id?: number
  roots: number
  visited: number
  seen_edges: number
  new_edges: number
  total: number
  message?: string
  next_run?: number
  updated: number
  result?: { verified?: boolean; canonical_edges?: number }
  params: {
    direction: 'incoming' | 'outgoing'
    depth: number
    year_from?: number
    year_to?: number
    lookback: number
    max_nodes: number
    max_edges: number
  }
}

export type JobItem = {
  title: string
  phase: string
  state: string
  depth: number
  source_id: string
  paper_id?: string
  reason?: string
}

export type JobDetail = { job: Job; items: JobItem[]; offset: number; limit: number }
export type JobAction = 'pause' | 'resume' | 'retry' | 'cancel'
export type JobControl = JobAction | 'limits'
export type JobLimits = { max_nodes: number; max_edges: number }

export type AdmissionContext = {
  signedIn: boolean
  isAdmin: boolean
  load: () => Promise<{ items: Admission[] }>
  stateLabel: (state: string) => string
}

export type CitationContext = {
  signedIn: boolean
  selected: string | null
  load: () => Promise<{ items: Job[] }>
  detail: () => Promise<JobDetail>
  change: (id: string, action: JobAction, limits?: JobLimits) => Promise<unknown>
  stateLabel: (state: string) => string
  itemState: (state: string) => string
  controls: (state: string) => JobControl[]
}
