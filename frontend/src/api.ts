export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method }
  if (body !== undefined) {
    init.headers = { 'Content-Type': 'application/json' }
    init.body = JSON.stringify(body)
  }
  const res = await fetch(`/api${path}`, init)
  if (!res.ok) {
    let detail = res.statusText
    try {
      const data = await res.json()
      if (typeof data.detail === 'string') detail = data.detail
      else if (Array.isArray(data.detail)) detail = data.detail.map((d: { msg: string }) => d.msg).join('; ')
    } catch {
      // not JSON; keep the status text
    }
    throw new ApiError(res.status, detail)
  }
  return (res.status === 204 ? undefined : await res.json()) as T
}

export const api = {
  get: <T>(path: string) => request<T>('GET', path),
  post: <T>(path: string, body?: unknown) => request<T>('POST', path, body ?? {}),
  put: <T>(path: string, body: unknown) => request<T>('PUT', path, body),
  patch: <T>(path: string, body: unknown) => request<T>('PATCH', path, body),
  delete: (path: string) => request<void>('DELETE', path),
}

export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'

export interface Job {
  id: number
  kind: string
  title: string
  status: JobStatus
  priority: number
  payload: Record<string, unknown>
  result: Record<string, unknown> | null
  progress: number | null
  message: string | null
  error: string | null
  cancel_requested: boolean
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface JobKind {
  kind: string
  title: string
}

export interface Library {
  id: number
  name: string
  path: string
  created_at: string
  check: {
    exists: boolean
    writable: boolean
    hardlinks: boolean | null
    free_bytes: number | null
    total_bytes: number | null
  }
}

export interface AppSettings {
  worker_concurrency: number
}

export interface Tool {
  name: string
  available: boolean
  path: string | null
  version: string | null
}

export interface SystemStatus {
  version: string
  python: string
  database_ok: boolean
  database_version: string | null
  config_dir: string
  config_dir_writable: boolean
  tools: Tool[]
}

export interface Ref {
  id: number
  name: string
}

export interface RomsetCounts {
  total: number
  wanted: number
  owned: number
  missing: number
  unwanted: number
  removed: number
  bios: number
}

export interface Romset {
  id: number
  name: string
  kind: 'dat' | 'custom'
  source: string
  system: Ref
  library: Ref
  folder_name: string
  path: string
  dat_version: string | null
  dat_imported_at: string | null
  counts: RomsetCounts
}

export type GameFilter = 'all' | 'owned' | 'missing' | 'unwanted' | 'removed' | 'bios'

export interface GameSummary {
  id: number
  name: string
  wanted: boolean
  owned: boolean
  dat_status: 'present' | 'removed'
  is_bios: boolean
  countable: boolean
  clone_of: string | null
  rom_count: number
  size: number | null
}

export interface GamePage {
  total: number
  items: GameSummary[]
}

export interface RomEntry {
  id: number
  name: string
  size: number | null
  crc32: string | null
  md5: string | null
  sha1: string | null
  sha256: string | null
  status: 'good' | 'baddump' | 'nodump'
}

export interface GameDetail {
  id: number
  name: string
  description: string | null
  clone_of: string | null
  clone_of_id: number | null
  category: string | null
  is_bios: boolean
  countable: boolean
  wanted: boolean
  owned: boolean
  dat_status: 'present' | 'removed'
  romset: Ref
  system: Ref
  roms: RomEntry[]
}

export interface SearchHit {
  id: number
  name: string
  romset_id: number
  romset_name: string
  system_name: string
  owned: boolean
  wanted: boolean
  dat_status: string
}

export interface SearchResult {
  matched_by: 'name' | 'checksum'
  items: SearchHit[]
}

export async function uploadDat(file: File, libraryId: number | null): Promise<Job> {
  const form = new FormData()
  form.append('file', file)
  if (libraryId !== null) form.append('library_id', String(libraryId))
  const res = await fetch('/api/dats', { method: 'POST', body: form })
  if (!res.ok) {
    const data = await res.json().catch(() => ({}))
    throw new ApiError(res.status, typeof data.detail === 'string' ? data.detail : res.statusText)
  }
  return res.json()
}
