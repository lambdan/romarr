<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { api, uploadFiles, type AppSettings, type Job } from '../api'
import ImportHistory from '../components/ImportHistory.vue'
import { formatBytes } from '../format'

const files = ref<File[]>([])
const dragging = ref(false)
const uploadProgress = ref<number | null>(null)
const job = ref<Job | null>(null)
const error = ref<string | null>(null)
const settings = ref<AppSettings | null>(null)
const scanning = ref(false)
let timer: number | undefined

const totalSize = computed(() => files.value.reduce((n, f) => n + f.size, 0))
const running = computed(() => job.value && (job.value.status === 'queued' || job.value.status === 'running'))
const result = computed(() => job.value?.result as Record<string, number> | null | undefined)

function addFiles(list: FileList | null | undefined) {
  if (list) files.value = [...files.value, ...Array.from(list)]
}

function onDrop(e: DragEvent) {
  dragging.value = false
  addFiles(e.dataTransfer?.files)
}

async function pollJob() {
  if (!job.value) return
  job.value = await api.get<Job>(`/jobs/${job.value.id}`)
  if (running.value) timer = window.setTimeout(pollJob, 1000)
}

async function start() {
  error.value = null
  uploadProgress.value = 0
  try {
    job.value = await uploadFiles(files.value, (p) => (uploadProgress.value = p))
    files.value = []
    await pollJob()
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    uploadProgress.value = null
  }
}

async function scanNow() {
  scanning.value = true
  try {
    job.value = await api.post<Job>('/import/scan', {})
    await pollJob()
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    scanning.value = false
  }
}

onMounted(async () => {
  settings.value = await api.get<AppSettings>('/settings').catch(() => null)
})
onUnmounted(() => window.clearTimeout(timer))
</script>

<template>
  <h1 class="h3 mb-4">Import</h1>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>

  <section class="card mb-4">
    <div class="card-body">
      <h2 class="h5">Upload</h2>
      <p class="small text-body-secondary">
        ROMs, disc images (cue/bin, CHD) or archives (zip, 7z, rar). Each file is matched by checksum and
        stored in the romset it belongs to; files that match nothing go to the
        <RouterLink to="/unmatched">Unmatched</RouterLink> queue. For many or very large files, use an import
        folder instead.
      </p>
      <label
        class="drop-zone d-block text-center p-4 mb-3"
        :class="{ dragging }"
        @dragover.prevent="dragging = true"
        @dragleave="dragging = false"
        @drop.prevent="onDrop"
      >
        <input class="visually-hidden" type="file" multiple @change="addFiles(($event.target as HTMLInputElement).files)" />
        <span class="fw-semibold">Drop files here</span> or <span class="text-primary text-decoration-underline">choose files</span>
      </label>
      <div v-if="files.length" class="d-flex flex-wrap gap-2 align-items-center">
        <span class="me-auto small">{{ files.length }} files · {{ formatBytes(totalSize) }}</span>
        <button class="btn btn-outline-secondary btn-sm" type="button" :disabled="uploadProgress !== null" @click="files = []">Clear</button>
        <button class="btn btn-primary" type="button" :disabled="uploadProgress !== null" @click="start">Import</button>
      </div>
      <div v-if="uploadProgress !== null" class="mt-3">
        <div class="small mb-1">Uploading… {{ Math.round(uploadProgress * 100) }}%</div>
        <div class="progress" role="progressbar" :aria-valuenow="Math.round(uploadProgress * 100)" aria-valuemin="0" aria-valuemax="100" aria-label="Upload progress">
          <div class="progress-bar" :style="{ width: `${uploadProgress * 100}%` }"></div>
        </div>
      </div>
      <div v-if="job" class="mt-3">
        <div v-if="running" class="d-flex align-items-center gap-2">
          <div class="spinner-border spinner-border-sm" aria-hidden="true"></div>
          <span>{{ job.message ?? 'Waiting to start…' }}</span>
        </div>
        <div v-else-if="job.status === 'failed'" class="alert alert-danger mb-0">{{ job.error }}</div>
        <div v-else-if="job.status === 'succeeded' && result" class="alert alert-success mb-0">
          {{ job.message ?? 'Done' }}
          <template v-if="result.unmatched"> · <RouterLink to="/unmatched">see unmatched files</RouterLink></template>
        </div>
      </div>
    </div>
  </section>

  <section class="card mb-4">
    <div class="card-body">
      <div class="d-flex flex-wrap gap-2 align-items-start">
        <h2 class="h5 me-auto">Import folders</h2>
        <button class="btn btn-outline-secondary btn-sm" type="button" :disabled="scanning" @click="scanNow">Check now</button>
      </div>
      <p class="small text-body-secondary mb-2">
        Checked every {{ settings?.import_scan_minutes ?? 1 }} minute(s). A file is picked up once it hasn't
        changed for 30 seconds. Change folders in <RouterLink to="/settings">Settings</RouterLink>.
      </p>
      <p class="small text-body-secondary mb-2">
        An old collection can go in as it is, archives and junk included: only archive members that match a game are
        extracted, and what matches nothing is checked again whenever a DAT is added.
      </p>
      <ul v-if="settings?.import_folders.length" class="mb-0 small">
        <li v-for="f in settings.import_folders" :key="f.path">
          <span class="font-monospace">{{ f.path }}</span> ·
          {{ f.after === 'leave' ? 'imported files are left in place' : f.after === 'delete' ? 'imported files are deleted' : `imported files are moved to ${f.move_to || f.path + '/imported'}` }},
          {{ f.unmatched === 'leave' ? 'unmatched ones are left in place' : f.unmatched === 'delete' ? 'unmatched ones are deleted' : `unmatched ones are moved to ${f.unmatched_to || f.path + '/unmatched'}` }}
        </li>
      </ul>
      <p v-else class="small mb-0">No import folders.</p>
    </div>
  </section>

  <h2 class="h5">Recent imports</h2>
  <ImportHistory :limit="50" />
</template>

<style scoped>
.drop-zone {
  border: 2px dashed #343946;
  border-radius: 0.5rem;
  cursor: pointer;
}
.drop-zone.dragging,
.drop-zone:hover {
  border-color: #5aa9ff;
}
.drop-zone:focus-within {
  outline: 2px solid #5aa9ff;
}
</style>
