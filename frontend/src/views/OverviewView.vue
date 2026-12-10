<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { api, type Job, type Library, type SystemStatus } from '../api'
import { usePolling } from '../polling'

const libraries = ref<Library[] | null>(null)
const jobs = ref<Job[]>([])
const status = ref<SystemStatus | null>(null)
const error = ref<string | null>(null)

const running = computed(() => jobs.value.filter((j) => j.status === 'running').length)
const queued = computed(() => jobs.value.filter((j) => j.status === 'queued').length)
const missingTools = computed(() => status.value?.tools.filter((t) => !t.available).map((t) => t.name) ?? [])

usePolling(async () => {
  try {
    const [libs, active] = await Promise.all([
      api.get<Library[]>('/libraries'),
      api.get<Job[]>('/jobs?limit=100'),
    ])
    libraries.value = libs
    jobs.value = active
    status.value ??= await api.get<SystemStatus>('/system/status')
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
}, 5000)
</script>

<template>
  <h1 class="h3 mb-4">Overview</h1>

  <div v-if="error" class="alert alert-danger">Can't reach romArr: {{ error }}</div>

  <div v-if="libraries && libraries.length === 0" class="alert alert-info">
    No libraries yet. <RouterLink to="/settings">Add the folder your ROMs will be stored in</RouterLink>
    to get started.
  </div>

  <div v-if="missingTools.length" class="alert alert-warning">
    Not found: {{ missingTools.join(', ') }}. Some features won't work until
    {{ missingTools.length === 1 ? 'it is' : 'they are' }} installed.
    <RouterLink to="/system">Details</RouterLink>
  </div>

  <div class="row g-3 mb-4">
    <div class="col-12 col-sm-6 col-lg-3">
      <div class="card h-100"><div class="card-body">
        <div class="stat-label">Libraries</div>
        <div class="stat-value">{{ libraries?.length ?? '—' }}</div>
      </div></div>
    </div>
    <div class="col-12 col-sm-6 col-lg-3">
      <div class="card h-100"><div class="card-body">
        <div class="stat-label">Jobs running</div>
        <div class="stat-value">{{ running }}</div>
        <div class="small text-body-secondary">{{ queued }} queued</div>
      </div></div>
    </div>
  </div>

  <p class="text-body-secondary">Romsets will appear here once DAT import is available.</p>
</template>
