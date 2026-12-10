/**
 * Browser sync client (File System Access API: Chrome/Edge, on localhost or HTTPS).
 * Same rules as romarr/sync_client.py: only files listed in .romarr/manifest.json and still
 * exactly as romArr wrote them are ever replaced or deleted.
 */
import { ApiError } from './api'

interface PlanEntry {
  path: string
  size: number
  sha1: string
}
interface SyncPlan {
  profile_id: number
  name: string
  games: number
  total_bytes: number
  entries: PlanEntry[]
  warnings: string[]
}
interface FileRecord {
  size: number
  sha1: string
  mtime: number
}
interface Manifest {
  version: number
  profile_id?: number
  profile_name?: string
  server?: string
  files: Record<string, FileRecord>
}

export interface SyncProgress {
  phase: 'checking' | 'copying' | 'done'
  done: number
  total: number
  current?: string
  log: string[]
}

// Hashing reads a whole file into memory (Web Crypto can't stream), so big files are
// compared by size and modification time only.
const HASH_LIMIT = 256 * 1024 * 1024
const MTIME_SLACK = 2

type Dir = FileSystemDirectoryHandle

export function browserSyncSupported(): boolean {
  return 'showDirectoryPicker' in window && window.isSecureContext
}

async function sha1(file: Blob): Promise<string | null> {
  if (file.size > HASH_LIMIT) return null
  const digest = await crypto.subtle.digest('SHA-1', await file.arrayBuffer())
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('')
}

function parts(rel: string): string[] {
  const p = rel.split('/')
  if (rel.startsWith('/') || p.some((x) => x === '' || x === '.' || x === '..') || rel.startsWith('.romarr'))
    throw new Error(`Refusing unsafe path ${rel}`)
  return p
}

async function dirFor(root: Dir, rel: string, create: boolean): Promise<[Dir, string] | null> {
  const p = parts(rel)
  let dir = root
  try {
    for (const name of p.slice(0, -1)) dir = await dir.getDirectoryHandle(name, { create })
  } catch {
    return null
  }
  return [dir, p[p.length - 1]]
}

async function getFile(root: Dir, rel: string): Promise<File | null> {
  const loc = await dirFor(root, rel, false)
  if (!loc) return null
  try {
    return await (await loc[0].getFileHandle(loc[1])).getFile()
  } catch {
    return null
  }
}

async function untouched(file: File, record: FileRecord): Promise<boolean> {
  if (file.size !== record.size) return false
  if (Math.abs(file.lastModified / 1000 - record.mtime) <= MTIME_SLACK) return true
  return (await sha1(file)) === record.sha1
}

async function loadManifest(root: Dir): Promise<Manifest> {
  try {
    const dir = await root.getDirectoryHandle('.romarr')
    const text = await (await (await dir.getFileHandle('manifest.json')).getFile()).text()
    const m = JSON.parse(text) as Manifest
    m.files ??= {}
    return m
  } catch {
    return { version: 1, files: {} }
  }
}

async function saveManifest(root: Dir, manifest: Manifest): Promise<void> {
  const dir = await root.getDirectoryHandle('.romarr', { create: true })
  const w = await (await dir.getFileHandle('manifest.json', { create: true })).createWritable()
  await w.write(JSON.stringify(manifest, null, 1))
  await w.close()
}

async function getJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init)
  if (!res.ok) throw new ApiError(res.status, `${res.status} ${url}`)
  return res.json()
}

export async function pickFolder(): Promise<Dir> {
  return (window as unknown as { showDirectoryPicker: (o: object) => Promise<Dir> }).showDirectoryPicker({ mode: 'readwrite' })
}

export async function syncToFolder(
  profileId: number,
  root: Dir,
  onProgress: (p: SyncProgress) => void,
): Promise<{ written: number; deleted: number; conflicts: number }> {
  const log: string[] = []
  const report = (p: Omit<SyncProgress, 'log'>) => onProgress({ ...p, log })
  const plan = await getJson<SyncPlan>(`/api/sync/${profileId}/plan`)
  const manifest = await loadManifest(root)
  if (manifest.profile_id !== undefined && manifest.profile_id !== profileId)
    throw new Error(`This folder is synced with another profile (${manifest.profile_name}): choose another folder`)
  const files = manifest.files
  const want = new Map(plan.entries.map((e) => [e.path, e]))
  const write: PlanEntry[] = []
  let conflicts = 0
  let checked = 0
  for (const e of plan.entries) {
    report({ phase: 'checking', done: checked++, total: plan.entries.length, current: e.path })
    const file = await getFile(root, e.path)
    const record = files[e.path]
    if (!file) write.push(e)
    else if (record && (await untouched(file, record))) {
      if (record.sha1 !== e.sha1) write.push(e)
    } else if (file.size === e.size && (await sha1(file)) === e.sha1) {
      files[e.path] = { size: e.size, sha1: e.sha1, mtime: file.lastModified / 1000 } // adopt
    } else {
      conflicts++
      log.push(`Skipped (a different file of yours is there): ${e.path}`)
    }
  }
  let deleted = 0
  for (const [rel, record] of Object.entries(files)) {
    if (want.has(rel)) continue
    const file = await getFile(root, rel)
    if (file && (await untouched(file, record))) {
      const loc = await dirFor(root, rel, false)
      if (loc) await loc[0].removeEntry(loc[1])
      deleted++
    }
    delete files[rel]
  }
  Object.assign(manifest, { profile_id: profileId, profile_name: plan.name, server: location.origin })
  await saveManifest(root, manifest)

  const total = write.reduce((n, e) => n + e.size, 0)
  let done = 0
  for (const [i, e] of write.entries()) {
    report({ phase: 'copying', done, total, current: e.path })
    const loc = await dirFor(root, e.path, true)
    if (!loc) throw new Error(`Can't create the folder for ${e.path}`)
    const handle = await loc[0].getFileHandle(loc[1], { create: true })
    const res = await fetch(`/api/sync/${profileId}/file?path=${encodeURIComponent(e.path)}`)
    if (!res.ok || !res.body) throw new ApiError(res.status, `Download of ${e.path} failed`)
    const writable = await handle.createWritable() // committed only when closed
    await res.body.pipeTo(writable)
    const written = await handle.getFile()
    if (written.size !== e.size || ((await sha1(written)) ?? e.sha1) !== e.sha1) {
      await loc[0].removeEntry(loc[1])
      throw new Error(`${e.path} arrived damaged`)
    }
    files[e.path] = { size: e.size, sha1: e.sha1, mtime: written.lastModified / 1000 }
    done += e.size
    if (i % 20 === 19) await saveManifest(root, manifest)
  }
  await saveManifest(root, manifest)
  await fetch(`/api/sync/${profileId}/done`, { method: 'POST' })
  log.push(`Done: ${write.length} copied, ${deleted} deleted, ${conflicts} skipped.`)
  report({ phase: 'done', done: total, total })
  return { written: write.length, deleted, conflicts }
}
