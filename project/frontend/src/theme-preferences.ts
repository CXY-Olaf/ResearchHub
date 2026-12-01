export type ThemePreference = 'light' | 'dark' | 'system'
export type ResolvedTheme = 'light' | 'dark'

export const THEME_STORAGE_KEY = 'research-hub.theme'
export const isThemePreference = (value: unknown): value is ThemePreference => value === 'light' || value === 'dark' || value === 'system'

export function readThemePreference(storage: Pick<Storage, 'getItem'>): ThemePreference {
  try { const value = storage.getItem(THEME_STORAGE_KEY); return isThemePreference(value) ? value : 'light' }
  catch { return 'light' }
}

export function resolveTheme(preference: ThemePreference, systemDark: boolean): ResolvedTheme {
  return preference === 'system' ? (systemDark ? 'dark' : 'light') : preference
}

let preference: ThemePreference = 'light'
let systemTheme: MediaQueryList | null = null
let initialized = false
const subscribers = new Set<() => void>()

function applyTheme() {
  const resolved = resolveTheme(preference, systemTheme?.matches || false)
  document.documentElement.dataset.theme = resolved
  document.documentElement.dataset.themePreference = preference
  document.documentElement.style.colorScheme = resolved
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', resolved === 'dark' ? '#1f1f1f' : '#ffffff')
}

export function initializeTheme() {
  if (initialized) return
  initialized = true
  try { preference = readThemePreference(window.localStorage) } catch { preference = 'light' }
  systemTheme = window.matchMedia('(prefers-color-scheme: dark)')
  systemTheme.addEventListener('change', () => { if (preference === 'system') applyTheme() })
  window.addEventListener('storage', event => {
    if (event.key !== THEME_STORAGE_KEY && event.key !== null) return
    try { preference = readThemePreference(window.localStorage) } catch { preference = 'light' }
    applyTheme()
    subscribers.forEach(subscriber => subscriber())
  })
  applyTheme()
}

export function setThemePreference(value: ThemePreference) {
  if (!isThemePreference(value)) return
  preference = value
  try { window.localStorage.setItem(THEME_STORAGE_KEY, value) } catch { /* The current window still applies the selection. */ }
  applyTheme()
  subscribers.forEach(subscriber => subscriber())
}

export const getThemePreference = () => preference
export function subscribeTheme(subscriber: () => void) {
  subscribers.add(subscriber)
  return () => { subscribers.delete(subscriber) }
}
