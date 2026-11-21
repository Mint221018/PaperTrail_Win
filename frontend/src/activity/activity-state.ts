const tones: Record<string, string> = {
  complete: 'success', reused: 'success',
  pending: 'waiting', waiting_quota: 'waiting', waiting_source: 'waiting',
  limited: 'waiting', needs_review: 'waiting', missing_year: 'waiting', completed_with_gaps: 'waiting',
  queued: 'active', working: 'active', fetching: 'active', processing: 'active', archiving: 'active',
  failed: 'problem', needs_auth: 'problem', missing: 'problem',
}

export function stateTone(state: string) {
  return 'activity-state-' + (tones[state] ?? 'quiet')
}

export function activityTime(seconds: number) {
  return new Date(seconds * 1000).toLocaleString('zh-CN', { hour12: false })
}

export function messageOf(problem: unknown) {
  return problem instanceof Error ? problem.message : '暂时无法读取，请重试。'
}

export const number = new Intl.NumberFormat('zh-CN').format
