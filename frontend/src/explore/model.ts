import type { Catalog, Observation, Period, Release, Scope, Statistics } from './types'

export const number = (n: number | null | undefined) => n == null ? '暂无' : n.toLocaleString('zh-CN')
export const percent = (n: number | null | undefined) => n == null ? '暂无' : (n * 100).toFixed(1) + '%'
export const delta = (n: number | null | undefined) => n == null ? '暂不可比' : (n > 0 ? '+' : '') + n.toFixed(2) + ' 个百分点'
export const interval = (a: string | number | undefined, b: string | number | undefined) =>
  a == null || b == null ? '' : a === b ? String(a) : a + ' 至 ' + b
export const grouped = (row: Observation, topic: number) =>
  row.topic_counts == null ? null : row.topic_counts[topic] ?? 0
export const ratio = (row: Observation, topic: number) =>
  row.population && row.topic_counts ? (row.topic_counts[topic] ?? 0) / row.population : null
export const key = (entry: Release, period: Period) => period === 'month' ? entry.job.monthly?.run_id || entry.job.id : entry.job.id

export function entries(catalog: Catalog, period: Period) {
  const filtered = [...catalog.items, ...(catalog.hotspot_context ? [catalog.hotspot_context] : [])]
    .filter(entry => period === 'month' ? entry.job.monthly?.months.length : entry.job.report?.annual?.years.length)
  return [...new Map(filtered.map(entry => [key(entry, period), entry])).values()]
}

export function chooseRelease(releases: Release[], period: Period, preferences: Scope, fallback?: Scope) {
  function matches(entry: Release, scope?: Scope) {
    return !!scope && entry.series.id === scope.series && (!scope.release || entry.job.id === scope.release)
      && (period === 'year' || !scope.stats_run || entry.job.monthly?.run_id === scope.stats_run)
  }
  return releases.find(entry => matches(entry, preferences)) || releases.find(entry => matches(entry, fallback)) || releases[0]
}

export function monthBack(month: string, width: number) {
  const [year, index] = month.split('-').map(Number)
  const step = year * 12 + index - width
  return Math.floor(step / 12) + '-' + String(step % 12 + 1).padStart(2, '0')
}

export function comparisonOptions(values: string[], period: Period, from: string, through: string, width: string) {
  const first = period === 'month' && through ? monthBack(through, Number(width)) : from
  return values.filter(value => value < first)
}

export function resultWindow(period: Period, stats: Statistics) {
  return period === 'month' ? interval(stats.month_from, stats.month_to) : interval(stats.year_from, stats.year_to)
}

export function canReadYear(entry: Release, from?: number, to?: number) {
  return entry.job.manifest?.frozen_member_years || (entry.job.params.year_from === from && entry.job.params.year_to === to)
}

/** Use the published snapshot and the original filters when drilling into a chart point. */
export function readingScope(entry: Release, period: Period, stats: Statistics, point?: Observation): Scope {
  const scope = { series: entry.series.id, release: entry.job.id }
  if (period === 'month') return { ...scope, stats_run: stats.stats_run ?? '', month_to: point?.label ?? stats.month_to ?? '',
    months: String(point ? 1 : stats.months ?? 1) }
  const from = point ? Number(point.label) : stats.year_from
  const to = point ? Number(point.label) : stats.year_to
  return canReadYear(entry, from, to) ? { ...scope, year_from: String(from), year_to: String(to) } : scope
}

export function hash(route: string, scope: Scope) {
  return '#' + route + '?' + new URLSearchParams(scope)
}
