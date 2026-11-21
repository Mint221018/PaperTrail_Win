import type { Paper } from '../search-types'
import type { ReadingContext } from '../reading-types'

export type Period = 'month' | 'year'
export type View = 'compare' | 'composition' | 'map'
export type Sort = 'activity' | 'growth'
export type Scope = Record<string, string>

export type Topic = {
  topic_no: number
  label: string
  summary?: string
  keywords: string[]
  member_count: number
  representative_papers?: Paper[]
}

export type Release = {
  series: { id: string; name: string }
  job: {
    id: string
    params: { year_from: number; year_to: number; sample_size?: number }
    manifest?: { frozen_member_years?: boolean }
    report?: { annual?: { years: { year: number; input_count?: number }[] } }
    monthly?: { run_id: string; months: string[]; default_window?: { month_to: string; months: number } }
  }
  topics: Topic[]
}

export type Catalog = { items: Release[]; default_hotspot?: Scope; hotspot_context?: Release }
export type Observation = {
  label: string
  count: number | null
  population: number | null
  topic_counts: Record<string, number> | null
  partial?: boolean
}
export type Direction = {
  topic: Topic
  count: number
  previous_count: number | null
  share: number | null
  previous_share: number | null
  delta_pp: number | null
  growth_status?: string
  is_active?: boolean
  is_rising?: boolean
  representative_papers?: Paper[]
}

export type Statistics = {
  status: string
  reason?: string
  items: Direction[]
  timeline: Observation[]
  usable_count: number
  eligible_count?: number
  input_count?: number
  abstract_count?: number
  date_coverage?: number
  unknown_month_count?: number
  excluded_count?: number
  current_observed?: boolean
  selection_complete?: boolean
  comparison_allowed?: boolean
  comparison_limited?: boolean
  comparison_mode?: string
  comparison_reasons?: string[]
  comparison_gap_months?: number
  comparison_gap_years?: number
  previous_from?: string | number
  previous_to?: string | number
  month_from?: string
  month_to?: string
  months?: number
  year_from?: number
  year_to?: number
  compare_to?: string | number
  stats_run?: string
  frozen_at?: string | number
  denominator?: string
  note?: string
  ranking_rules?: { active_top: number; active_min_count: number; rising_min_count: number; rising_min_delta_pp: number }
}
export type MapView = 'xy' | 'xz' | 'yz' | '3d'
export type MapScope = 'window' | 'release'
export type Point = { paper_id: string; title: string; topic_no: number; x: number; y: number; z: number }
export type Landscape = {
  items: Point[]
  sample_size: number
  population_size: number
  limit: number
  dimensions: number
  explained_variance: number[]
  window: [string | number, string | number]
  reason?: string
}

export type ExploreContext = {
  preferences: URLSearchParams
  catalog: (query: Scope) => Promise<Catalog>
  statistics: (query: Scope) => Promise<Statistics>
  landscape: (query: Scope) => Promise<Landscape>
  samples: (query: Scope) => Promise<{ items: Paper[] }>
  reading: ReadingContext
  search: (query: string) => void
  suggest: (input: HTMLInputElement) => HTMLElement
}
