// Minimal typed client for the Xenarch management API.
// The management token comes from the URL fragment (#token=...) set by start.ps1, is moved to
// sessionStorage and removed from the address bar. Bearer auth (no cookies) avoids CSRF.

const KEY = 'xenarch.token'

export function captureToken(): void {
  const m = window.location.hash.match(/token=([A-Za-z0-9_-]+)/)
  if (m) {
    sessionStorage.setItem(KEY, m[1])
    history.replaceState(null, '', window.location.pathname)
  }
}

export function hasToken(): boolean {
  return !!sessionStorage.getItem(KEY)
}

export function setToken(t: string): void {
  sessionStorage.setItem(KEY, t.trim())
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export async function api<T = any>(
  path: string,
  opts: { method?: string; body?: unknown; form?: FormData } = {},
): Promise<T> {
  const headers: Record<string, string> = { Authorization: `Bearer ${sessionStorage.getItem(KEY) ?? ''}` }
  let body: BodyInit | undefined
  if (opts.form) body = opts.form
  else if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(opts.body)
  }
  const r = await fetch(`/api${path}`, { method: opts.method ?? (body ? 'POST' : 'GET'), headers, body })
  const text = await r.text()
  let data: any
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = text
  }
  if (!r.ok) {
    const detail = data?.detail
    throw new ApiError(r.status, typeof detail === 'string' ? detail : JSON.stringify(detail ?? data ?? r.statusText))
  }
  return data as T
}

export function fmtUsd(v: number | null | undefined, digits = 3): string {
  return v === null || v === undefined ? 'unknown' : `$${v.toFixed(digits)}`
}

export function fmtNum(v: number | null | undefined, digits = 1, unit = ''): string {
  return v === null || v === undefined ? 'unknown' : `${v.toFixed(digits)}${unit}`
}

export function fmtAge(ts: number | null | undefined): string {
  if (!ts) return 'never'
  const s = Math.max(0, Date.now() / 1000 - ts)
  if (s < 90) return `${Math.round(s)} s ago`
  if (s < 5400) return `${Math.round(s / 60)} min ago`
  return `${(s / 3600).toFixed(1)} h ago`
}

export function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}
