<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { api, type Library, type Romset, type SystemStatus } from '../api'
import RomsetProgress from '../components/RomsetProgress.vue'
import { usePolling } from '../polling'

const romsets = ref<Romset[] | null>(null)
const libraries = ref<Library[] | null>(null)
const status = ref<SystemStatus | null>(null)
const error = ref<string | null>(null)

const totals = computed(() => {
  const list = romsets.value ?? []
  return {
    owned: list.reduce((n, r) => n + r.counts.owned, 0),
    wanted: list.reduce((n, r) => n + r.counts.wanted, 0),
  }
})
const missingTools = computed(() => status.value?.tools.filter((t) => !t.available).map((t) => t.name) ?? [])

usePolling(async () => {
  try {
    ;[romsets.value, libraries.value] = await Promise.all([
      api.get<Romset[]>('/romsets'),
      api.get<Library[]>('/libraries'),
    ])
    status.value ??= await api.get<SystemStatus>('/system/status')
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
}, 10000)

function percent(r: Romset) {
  return r.counts.wanted ? Math.floor((r.counts.owned / r.counts.wanted) * 100) : 0
}
</script>

<template>
  <div class="d-flex flex-wrap gap-2 align-items-center mb-4">
    <h1 class="h3 mb-0 me-auto">Overview</h1>
    <RouterLink to="/romsets/add" class="btn btn-primary">+ Add romset</RouterLink>
  </div>

  <div v-if="error" class="alert alert-danger">Can't reach romArr: {{ error }}</div>
  <div v-if="libraries && libraries.length === 0" class="alert alert-info">
    No libraries yet. <RouterLink to="/settings">Add the folder your ROMs will be stored in</RouterLink>
    to get started.
  </div>
  <div v-if="missingTools.length" class="alert alert-warning">
    Not found: {{ missingTools.join(', ') }}. <RouterLink to="/system">Details</RouterLink>
  </div>

  <div class="row g-3 mb-4">
    <div class="col-6 col-lg-3">
      <div class="card h-100"><div class="card-body">
        <div class="stat-label">Romsets</div>
        <div class="stat-value">{{ romsets?.length ?? '—' }}</div>
      </div></div>
    </div>
    <div class="col-6 col-lg-3">
      <div class="card h-100"><div class="card-body">
        <div class="stat-label">Wanted games owned</div>
        <div class="stat-value">
          {{ totals.owned.toLocaleString() }}
          <span class="fs-6 text-body-secondary fw-normal">/ {{ totals.wanted.toLocaleString() }}</span>
        </div>
      </div></div>
    </div>
  </div>

  <p v-if="romsets && romsets.length === 0" class="text-body-secondary">
    No romsets yet. <RouterLink to="/romsets/add">Import a DAT</RouterLink> to add one.
  </p>

  <div class="row g-3">
    <div v-for="r in romsets ?? []" :key="r.id" class="col-12 col-md-6 col-xl-4">
      <RouterLink :to="`/romsets/${r.id}`" class="card h-100 text-decoration-none text-body romset-card">
        <div class="card-body d-flex flex-column gap-2">
          <div class="d-flex justify-content-between gap-2 align-items-start">
            <span class="fw-semibold">{{ r.name }}</span>
            <span class="badge text-bg-dark border flex-shrink-0">{{ r.source }}</span>
          </div>
          <RomsetProgress :counts="r.counts" />
          <div class="d-flex justify-content-between small text-body-secondary">
            <span>{{ r.counts.owned.toLocaleString() }} / {{ r.counts.wanted.toLocaleString() }} · {{ percent(r) }}%</span>
            <span>{{ r.library.name }}</span>
          </div>
        </div>
      </RouterLink>
    </div>
  </div>
</template>

<style scoped>
.romset-card:hover {
  border-color: #5aa9ff;
}
</style>
