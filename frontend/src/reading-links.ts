/** Source records can link only to HTTP(S); local files use the paper-serving endpoint. */
export function externalUrl(value?: string | null) {
  try {
    const url = new URL(value ?? '')
    if (url.protocol === 'https:' || url.protocol === 'http:') return url.href
  } catch {
    return undefined
  }
}

export function localPaperUrl(value?: string) {
  return value?.startsWith('/api/paper-file?') ? value : undefined
}
