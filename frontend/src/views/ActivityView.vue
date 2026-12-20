<script setup lang="ts">
import { computed, ref } from 'vue'
import { api, type Job, type JobKind, type JobStatus } from '../api'
import ImportHistory from '../components/ImportHistory.vue'
import { formatDuration, formatTime } from '../format'
import { usePolling } from '../polling'

const jobs = ref<Job[]>([])
const kinds = ref<JobKind[]>([])
const error = ref<string | null>(null)
const busy = ref(false)

const active = computed(() => jobs.value.filter((j) => j.status === 'running' || j.status === 'queued'))
const history = computed(() => jobs.value.filter((j) => j.status !== 'running' && j.status !== 'queued'))

const badge: Record<JobStatus, string> = {
  queued: 'text-bg-secondary',
  running: 'text-bg-primary',
  succeeded: 'text-bg-success',
  failed: 'text-bg-danger',
  cancelled: 'text-bg-dark border',
}

async function load() {
  try {
    jobs.value = await api.get<Job[]>('/jobs?limit=100')
    if (!kinds.value.length) kinds.value = await api.get<JobKind[]>('/jobs/kinds')
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function start(kind: string) {
  busy.value = true
  try {
    await api.post('/jobs', { kind })
    await load()
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}

async function cancel(job: Job) {
  try {
    await api.post(`/jobs/${job.id}/cancel`)
    await load()
  } catch (e) {
    error.value = (e as Error).message
  }
}

usePolling(load, 2000)

// Job history is collapsed unless this browser left it open.
const showJobs = ref(localStorage.getItem('activity.showJobs') === '1')
function toggleJobs(event: Event) {
  showJobs.value = (event.target as HTMLDetailsElement).open
  localStorage.setItem('activity.showJobs', showJobs.value ? '1' : '0')
}
</script>

<template>
  <div class="d-flex flex-wrap gap-2 align-items-center mb-4">
    <h1 class="h3 mb-0 me-auto">Activity</h1>
    <button
      v-for="k in kinds"
      :key="k.kind"
      class="btn btn-outline-secondary"
      type="button"
      :disabled="busy"
      @click="start(k.kind)"
    >
      Run: {{ k.title }}
    </button>
    <a class="btn btn-outline-secondary" href="/api/system/logs">Download logs</a>
  </div>

  <div v-if="error" class="alert alert-danger">{{ error }}</div>

  <h2 class="h5">Running and queued</h2>
  <p v-if="!active.length" class="text-body-secondary">Nothing is running.</p>
  <div v-for="job in active" :key="job.id" class="card mb-2">
    <div class="card-body d-flex flex-wrap gap-3 align-items-center">
      <div class="flex-grow-1" style="min-width: 240px">
        <div class="fw-semibold">
          {{ job.title }}
          <span class="badge ms-1" :class="badge[job.status]">{{ job.status }}</span>
        </div>
        <div class="small text-body-secondary">
          {{ job.cancel_requested ? 'Cancelling…' : job.message ?? 'Waiting for a free worker' }}
        </div>
      </div>
      <div v-if="job.status === 'running'" class="flex-grow-1" style="min-width: 160px">
        <div class="progress" role="progressbar" :aria-valuenow="Math.round((job.progress ?? 0) * 100)" aria-valuemin="0" aria-valuemax="100" :aria-label="`${job.title} progress`">
          <div class="progress-bar" :style="{ width: `${(job.progress ?? 0) * 100}%` }"></div>
        </div>
      </div>
      <button class="btn btn-sm btn-outline-secondary" type="button" :disabled="job.cancel_requested" @click="cancel(job)">
        Cancel
      </button>
    </div>
  </div>

  <h2 class="h5 mt-4">Import history</h2>
  <p class="small text-body-secondary">Every file romArr has looked at, and what became of it.</p>
  <ImportHistory :limit="100" />

  <details class="mt-4" :open="showJobs" @toggle="toggleJobs">
    <summary class="h5 mb-3">Job history</summary>
  <p v-if="!history.length" class="text-body-secondary">No finished jobs yet.</p>
  <div v-else class="table-responsive">
    <table class="table align-middle">
      <thead>
        <tr>
          <th scope="col">Job</th>
          <th scope="col">Status</th>
          <th scope="col">Started</th>
          <th scope="col">Took</th>
          <th scope="col">Details</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="job in history" :key="job.id">
          <th scope="row" class="fw-medium">{{ job.title }}</th>
          <td><span class="badge" :class="badge[job.status]">{{ job.status }}</span></td>
          <td class="text-body-secondary">{{ formatTime(job.started_at ?? job.created_at) }}</td>
          <td class="text-body-secondary">{{ formatDuration(job.started_at, job.finished_at) }}</td>
          <td>
            <span v-if="job.error" class="text-danger-emphasis">{{ job.error }}</span>
            <span v-else class="text-body-secondary">{{ job.message }}</span>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
  </details>
</template>
