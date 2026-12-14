export const API_BASE: string = import.meta.env.VITE_API_BASE_URL ?? '/api'

export class ApiError extends Error {
  status: number
  detail: unknown
  body: Record<string, unknown> | null
  constructor(status: number, message: string, detail: unknown, body: Record<string, unknown> | null) {
    super(message)
    this.status = status
    this.detail = detail
    this.body = body
  }
  /** Id of the newest draft version on a 409 conflict. */
  get latestVersionId(): string | undefined {
    const v = this.body?.latest_version_id ?? (this.detail as Record<string, unknown> | null)?.latest_version_id
    return typeof v === 'string' ? v : undefined
  }
}

function messageOf(detail: unknown, status: number): string {
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') {
    const d = detail as Record<string, unknown>
    if (typeof d.message === 'string') return d.message
  }
  if (Array.isArray(detail)) return detail.map((e) => (e as { msg?: string }).msg ?? '').join('; ')
  return `Request failed (${status})`
}

// Behind IAP the proxy adds the signed X-Goog-IAP-JWT-Assertion header to same-origin requests and
// the backend verifies it. No credentials are stored here.
// VITE_DEV_BEARER_TOKEN is honoured in dev builds only.
function headers(extra?: Record<string, string>): Record<string, string> {
  const h: Record<string, string> = { ...extra }
  const dev = import.meta.env.DEV ? (import.meta.env.VITE_DEV_BEARER_TOKEN as string | undefined) : undefined
  if (dev) h.Authorization = `Bearer ${dev}`
  return h
}

async function send(path: string, init: RequestInit): Promise<Response> {
  const res = await fetch(API_BASE + path, { credentials: 'same-origin', ...init })
  if (!res.ok) {
    let body: Record<string, unknown> | null = null
    try {
      body = (await res.json()) as Record<string, unknown>
    } catch {
      body = null
    }
    const detail = body?.detail ?? null
    throw new ApiError(res.status, messageOf(detail, res.status), detail, body)
  }
  return res
}

export async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await send(path, {
    method,
    headers: headers(body === undefined ? undefined : { 'Content-Type': 'application/json' }),
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

export async function upload<T>(method: string, path: string, form: FormData): Promise<{ status: number; data: T }> {
  const res = await send(path, { method, headers: headers(), body: form })
  return { status: res.status, data: (await res.json()) as T }
}

export async function download(path: string, init?: { method?: string; body?: unknown }): Promise<Blob> {
  const res = await send(path, {
    method: init?.method ?? 'GET',
    headers: headers(init?.body === undefined ? undefined : { 'Content-Type': 'application/json' }),
    body: init?.body === undefined ? undefined : JSON.stringify(init.body),
  })
  return res.blob()
}

export const get = <T>(path: string) => request<T>('GET', path)
export const post = <T>(path: string, body?: unknown) => request<T>('POST', path, body)
export const put = <T>(path: string, body?: unknown) => request<T>('PUT', path, body)
export const patch = <T>(path: string, body?: unknown) => request<T>('PATCH', path, body)
export const del = <T = void>(path: string) => request<T>('DELETE', path)
