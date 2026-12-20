<script setup lang="ts">
import { ask } from '../dialog'
import { ref } from 'vue'
import { api, type Job } from '../api'
import { formatBytes, formatTime } from '../format'
import { usePolling } from '../polling'
import BulkScanReport from './BulkScanReport.vue'

interface CleanupInfo {
  files: number
  bytes: number
}
interface BulkResult {
  path: string
  games: number
  imported: number
  partial: number
  duplicates: number
  unmatched: number
  failed: number
  files: number
  sources: number
  bytes_read: number
  cleanup: { duplicates: CleanupInfo; imported: CleanupInfo }
  cleaned: Partial<Record<'duplicates' | 'imported', CleanupInfo>>
}

const path = ref('/import')
const queueUnmatched = ref(false)
const scans = ref<Job[]>([])
const error = ref<string | null>(null)
const busy = ref(false)
const openReports = ref(new Set<number>())

function toggleReport(id: number) {
  const next = new Set(openReports.value)
  if (!next.delete(id)) next.add(id)
  openReports.value = next
}

function result(job: Job): BulkResult | null {
  return (job.result as unknown as BulkResult) ?? null
}

async function load() {
  scans.value = await api.get<Job[]>('/jobs?kind=import.bulk_scan&limit=5')
}

async function start() {
  busy.value = true
  error.value = null
  try {
    await api.post('/import/bulk', { path: path.value, queue_unmatched: queueUnmatched.value })
    await load()
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}

async function cleanup(job: Job, what: 'duplicates' | 'imported') {
  const info = result(job)?.cleanup[what]
  if (!info) return
  const text =
    what === 'duplicates'
      ? `Delete ${info.files} files (${formatBytes(info.bytes)}) that only held games you already had?`
      : `Delete ${info.files} files (${formatBytes(info.bytes)}) whose contents are now in the library?`
  if (!await ask(`${text}\n\nThis deletes them from ${result(job)?.path}; it can't be undone.`)) return
  try {
    await api.post(`/import/bulk/${job.id}/cleanup`, { what })
    window.setTimeout(load, 1500)
  } catch (e) {
    error.value = (e as Error).message
  }
}

usePolling(load, 3000)
</script>

<template>
  <section class="card mb-4">
    <div class="card-body">
      <h2 class="h5">Bulk scan a folder</h2>
      <p class="small text-body-secondary">
        For a folder of old collections mounted into the container: every file (and archive) in it is checked, and
        whatever a romset wants is imported. Files are left where they are: nothing in the folder is changed. Afterwards a report shows what was useful and what is junk.
        Archives are checked by their listing first, so ones holding nothing useful are never unpacked.
      </p>
      <div v-if="error" class="alert alert-danger">{{ error }}</div>
      <form class="row g-2 align-items-end" @submit.prevent="start">
        <div class="col-12 col-md">
          <label for="bulk-path" class="form-label small">Folder inside the container</label>
          <input id="bulk-path" v-model="path" class="form-control font-monospace" required />
        </div>
        <div class="col-12 col-md-auto">
          <div class="form-check mb-2">
            <input id="bulk-queue" v-model="queueUnmatched" class="form-check-input" type="checkbox" />
            <label class="form-check-label small" for="bulk-queue">List unmatched files in the Unmatched queue</label>
          </div>
        </div>
        <div class="col-12 col-md-auto">
          <button class="btn btn-primary w-100" type="submit" :disabled="busy">Scan</button>
        </div>
      </form>

      <div v-for="job in scans" :key="job.id" class="border rounded p-3 mt-3">
        <div class="d-flex flex-wrap gap-2 align-items-baseline">
          <span class="font-monospace me-auto text-break">{{ (job.payload as { path?: string }).path }}</span>
          <span class="small text-body-secondary">{{ formatTime(job.created_at) }}</span>
        </div>
        <div v-if="job.status === 'queued' || job.status === 'running'" class="d-flex align-items-center gap-2 mt-2">
          <div class="spinner-border spinner-border-sm" aria-hidden="true"></div>
          <span>{{ job.message ?? 'Waiting to start…' }}</span>
          <span v-if="job.progress != null" class="small text-body-secondary">{{ Math.round(job.progress * 100) }}%</span>
        </div>
        <div v-else-if="job.status !== 'succeeded'" class="text-danger-emphasis mt-2">{{ job.error ?? job.status }}</div>
        <template v-else-if="result(job)">
          <dl class="row small mb-2 mt-2">
            <dt class="col-6 col-md-3 fw-normal text-body-secondary">Files checked</dt>
            <dd class="col-6 col-md-3">{{ result(job)!.files.toLocaleString() }} ({{ formatBytes(result(job)!.bytes_read) }} read)</dd>
            <dt class="col-6 col-md-3 fw-normal text-body-secondary">Games imported</dt>
            <dd class="col-6 col-md-3 text-success-emphasis">{{ result(job)!.games.toLocaleString() }}</dd>
            <dt class="col-6 col-md-3 fw-normal text-body-secondary">Already owned (duplicates)</dt>
            <dd class="col-6 col-md-3">{{ result(job)!.duplicates.toLocaleString() }}</dd>
            <dt class="col-6 col-md-3 fw-normal text-body-secondary">Match nothing</dt>
            <dd class="col-6 col-md-3">{{ result(job)!.unmatched.toLocaleString() }}</dd>
            <template v-if="result(job)!.partial">
              <dt class="col-6 col-md-3 fw-normal text-body-secondary">Partly owned games</dt>
              <dd class="col-6 col-md-3">{{ result(job)!.partial.toLocaleString() }} files</dd>
            </template>
            <template v-if="result(job)!.failed">
              <dt class="col-6 col-md-3 fw-normal text-body-secondary">Failed</dt>
              <dd class="col-6 col-md-3 text-danger-emphasis">{{ result(job)!.failed.toLocaleString() }}</dd>
            </template>
          </dl>
          <div class="d-flex flex-wrap gap-2">
            <button class="btn btn-sm btn-outline-secondary" type="button" :aria-expanded="openReports.has(job.id)" @click="toggleReport(job.id)">
              {{ openReports.has(job.id) ? 'Hide report' : 'Report: what was useful, what is junk' }}
            </button>
            <template v-for="what in ['duplicates', 'imported'] as const" :key="what">
              <span v-if="result(job)!.cleaned[what]" class="small text-body-secondary align-self-center">
                Deleted {{ result(job)!.cleaned[what]!.files }} {{ what === 'duplicates' ? 'duplicate' : 'imported' }} files
                ({{ formatBytes(result(job)!.cleaned[what]!.bytes) }}).
              </span>
              <button
                v-else-if="result(job)!.cleanup[what].files"
                class="btn btn-sm btn-outline-danger"
                type="button"
                @click="cleanup(job, what)"
              >
                <template v-if="what === 'duplicates'">Delete duplicates</template>
                <template v-else>Delete everything that's now in the library</template>
                ({{ result(job)!.cleanup[what].files }} files, {{ formatBytes(result(job)!.cleanup[what].bytes) }})
              </button>
            </template>
          </div>
          <BulkScanReport v-if="openReports.has(job.id)" :job-id="job.id" />
        </template>
      </div>
    </div>
  </section>
</template>
