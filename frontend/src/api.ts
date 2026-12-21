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
  if (res.status === 401 && !path.startsWith('/auth/')) window.dispatchEvent(new Event('romarr:login'))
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
  delete: <T = void>(path: string) => request<T>('DELETE', path),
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

export interface ImportFolder {
  path: string
  after: 'leave' | 'move' | 'delete'
  move_to: string | null
  unmatched: 'leave' | 'move' | 'delete'
  unmatched_to: string | null
}

export interface AppSettings {
  worker_concurrency: number
  import_folders: ImportFolder[]
  import_scan_minutes: number
  region_priority: string[]
  language_priority: string[]
  recycle_bin_days: number
  verify_interval_days: number
  verify_every_minutes: number
  backup_keep: number
  cover_art_online: boolean
  cover_art_folder: string | null
}

export interface Tool {
  name: string
  available: boolean
  path: string | null
  version: string | null
  optional: boolean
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
  storage_format: StorageFormat
  dat_version: string | null
  dat_imported_at: string | null
  counts: RomsetCounts
  size_on_disk: number
}

export type StorageFormat = 'auto' | 'torrentzip' | 'raw' | 'chd' | 'rvz'

export type GameFilter = 'all' | 'owned' | 'missing' | 'unwanted' | 'removed' | 'bios'

export interface GameSummary {
  id: number
  name: string
  wanted: boolean
  owned: boolean
  partial: boolean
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
  stored: StoredFileEntry[]
  missing_rom_ids: number[]
}

export interface StoredFileEntry {
  id: number
  path: string
  format: 'raw' | 'torrentzip' | 'chd' | 'rvz'
  size: number
  sha1: string
  hardlinked: boolean
  files: string[]
}

export type ImportResultKind = 'imported' | 'partial' | 'duplicate' | 'sheet' | 'unmatched' | 'failed'

export interface ImportEvent {
  id: number
  created_at: string
  job_id: number | null
  source: string
  source_path: string
  name: string
  size: number | null
  sha1: string | null
  result: ImportResultKind
  message: string | null
  game: Ref | null
  romset: Ref | null
}

export interface ImportHistory {
  total: number
  items: ImportEvent[]
}

export interface UnmatchedSuggestion {
  game_id: number
  game_name: string
  romset_name: string
  similarity: number
}

export interface UnmatchedItem {
  id: number
  name: string
  path: string
  found_in: string | null
  source: string
  size: number
  crc32: string
  sha1: string
  status: 'pending' | 'ignored'
  created_at: string
  suggestions: UnmatchedSuggestion[]
}

export interface UnmatchedPage {
  total: number
  items: UnmatchedItem[]
}

export interface UnmatchedCount {
  key: string
  count: number
  size: number
}

export interface UnmatchedSummary {
  total: number
  sources: UnmatchedCount[]
  extensions: UnmatchedCount[]
  folders: UnmatchedCount[]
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

/** Upload files with progress (fetch can't report upload progress). */
export function uploadFiles(files: File[], onProgress: (fraction: number) => void): Promise<Job> {
  return new Promise((resolve, reject) => {
    const form = new FormData()
    for (const f of files) form.append('files', f, f.name)
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api/import/upload')
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total)
    }
    xhr.onload = () => {
      let data: { detail?: unknown } = {}
      try {
        data = JSON.parse(xhr.responseText)
      } catch {
        /* not JSON */
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data as Job)
      else reject(new ApiError(xhr.status, typeof data.detail === 'string' ? data.detail : xhr.statusText))
    }
    xhr.onerror = () => reject(new ApiError(0, 'Upload failed: connection lost'))
    xhr.send(form)
  })
}

export interface CollectionRules {
  romset_ids: number[]
  system_ids: number[]
  query: string | null
  one_g1r: boolean
  include_unreleased: boolean
  include_bios: boolean
  wanted_only: boolean
  owned: 'any' | 'owned' | 'missing'
}

export interface GameCollection {
  id: number
  name: string
  kind: 'manual' | 'rules'
  rules: CollectionRules | null
  created_at: string
  games: number
  owned: number
}

export interface CollectionGame extends GameSummary {
  romset_id: number
  romset_name: string
}

export interface ExportSource {
  romset_id?: number
  collection_id?: number
  game_ids?: number[]
}

export interface ExportOptions {
  one_g1r: boolean
  format: 'as_stored' | 'raw' | 'zip' | '7z'
  naming: 'no-intro' | 'goodset'
  layout: 'flat' | 'alpha' | 'chunks'
  max_per_folder: number
  preset: 'default' | 'pocket' | 'retroarch'
  system_folders: 'auto' | 'always' | 'never'
  include_bios: boolean
  m3u: boolean
  hardlinks: boolean
}

export interface ExportPreview {
  games: number
  missing: number
  files: number
  total_bytes: number
  sizes_known: boolean
  warnings: string[]
  entries: { path: string; size: number | null }[]
  download_name: string
}

/** Same encoding as the server: base64url of the JSON, without padding. */
export function exportSpec(source: ExportSource, options: ExportOptions): string {
  const bytes = new TextEncoder().encode(JSON.stringify({ source, options }))
  let bin = ''
  for (const b of bytes) bin += String.fromCharCode(b)
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

export interface Backup {
  name: string
  size: number
  created_at: string
}

export interface BackupDetails {
  name: string
  created_at: string
  app_version: string
  counts: Record<string, number>
  libraries: { id: number; name: string; path: string }[]
}

export async function uploadBackup(file: File): Promise<BackupDetails> {
  const form = new FormData()
  form.append('file', file)
  const res = await fetch('/api/backups/upload', { method: 'POST', body: form })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new ApiError(res.status, typeof data.detail === 'string' ? data.detail : res.statusText)
  return data
}

export interface PatchGameRef {
  id: number
  name: string
  romset_name: string
  owned: boolean
}

export interface RomPatch {
  id: number
  name: string
  format: 'ips' | 'bps' | 'ups' | 'xdelta'
  size: number
  source_crc32: string | null
  target_crc32: string | null
  created_at: string
  suggested: PatchGameRef[]
  base_game: PatchGameRef | null
  result_game: PatchGameRef | null
}

export async function uploadPatch(file: File): Promise<RomPatch> {
  const form = new FormData()
  form.append('file', file)
  const res = await fetch('/api/patches', { method: 'POST', body: form })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new ApiError(res.status, typeof data.detail === 'string' ? data.detail : res.statusText)
  return data
}

export interface SyncProfile {
  id: number
  name: string
  source: ExportSource
  options: ExportOptions
  last_synced_at: string | null
  created_at: string
}
