export type AdminGroup = {
  label: string
  links: { path: string; label: string }[]
}
export type AdminSection = { node: HTMLElement; refresh: () => Promise<void>; dispose: () => void }
export type AdminContext = {
  path: string
  access: 'admin' | 'member' | 'guest'
  groups: AdminGroup[]
  load: () => Promise<AdminSection | null>
}
