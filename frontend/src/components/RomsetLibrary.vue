<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api, type Job, type Library, type Romset } from '../api'
import { formatBytes } from '../format'

interface Plan {
  files: number
  bytes: number
  source: string
  target: string
  free: number | null
  problem: string | null
}

const props = defineProps<{ romset: Romset }>()
const emit = defineEmits<{ changed: [message: string] }>()

const libraries = ref<Library[]>([])
const chosen = ref<number | null>(null)
const plan = ref<Plan | null>(null)
const moveFiles = ref(true)
const running = ref<string | null>(null)
const error = ref<string | null>(null)

async function choose(event: Event) {
  const id = Number((event.target as HTMLSelectElement).value)
  error.value = null
  plan.value = null
  chosen.value = id === props.romset.library.id ? null : id
  if (chosen.value === null) return
  moveFiles.value = true
  try {
    plan.value = await api.get<Plan>(`/romsets/${props.romset.id}/library?library_id=${id}`)
  } catch (e) {
    error.value = (e as Error).message
  }
}

function cancel() {
  chosen.value = null
  plan.value = null
  error.value = null
}

async function apply() {
  if (chosen.value === null) return
  error.value = null
  running.value = moveFiles.value ? 'Moving files…' : 'Switching…'
  try {
    let job = await api.post<Job>(`/romsets/${props.romset.id}/library`, {
      library_id: chosen.value,
      move_files: moveFiles.value,
    })
    while (job.status === 'queued' || job.status === 'running') {
      await new Promise((r) => setTimeout(r, 1000))
      job = await api.get<Job>(`/jobs/${job.id}`)
      if (job.message) running.value = job.message
    }
    if (job.status === 'failed') {
      error.value = job.error
    } else {
      cancel()
      emit('changed', job.message ?? 'Library changed')
    }
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    running.value = null
  }
}

onMounted(async () => {
  libraries.value = await api.get<Library[]>('/libraries').catch(() => [])
})
</script>

<template>
  <label for="romset-library" class="text-body-secondary">Library</label>
  <select
    id="romset-library"
    class="form-select form-select-sm w-auto"
    :value="chosen ?? romset.library.id"
    :disabled="!!running || libraries.length < 2"
    @change="choose"
  >
    <option v-for="l in libraries" :key="l.id" :value="l.id">{{ l.name }} ({{ l.path }})</option>
  </select>

  <div v-if="chosen !== null" class="card w-100 mt-1">
    <div class="card-body py-2">
      <div v-if="error" class="alert alert-danger py-2 mb-2">{{ error }}</div>
      <template v-if="plan">
        <div v-if="plan.problem" class="alert alert-warning py-2 mb-2">{{ plan.problem }}</div>
        <template v-else>
          <div class="form-check mb-2">
            <input id="move-files" v-model="moveFiles" class="form-check-input" type="checkbox" :disabled="!!running" />
            <label for="move-files" class="form-check-label">
              Move files ({{ plan.files.toLocaleString() }} files, {{ formatBytes(plan.bytes) }})
            </label>
          </div>
          <div class="font-monospace text-break mb-2">
            {{ plan.source }} <span class="text-body-secondary">→</span> {{ plan.target }}
          </div>
          <p v-if="moveFiles" class="text-body-secondary mb-2">
            Each file is copied, checked against its checksum, then deleted from the old folder. Files already in the
            new library (another romset with the same game) are hardlinked instead.
            <template v-if="plan.free !== null"> Free there: {{ formatBytes(plan.free) }}.</template>
          </p>
          <p v-else class="text-body-secondary mb-2">
            You moved the folder yourself: romArr only switches to the new library, then scans the folder. Files it
            can't find there are forgotten (if the whole folder is missing, nothing is).
          </p>
          <div v-if="moveFiles && plan.free !== null && plan.free < plan.bytes" class="alert alert-warning py-2 mb-2">
            Not enough free space in the new library.
          </div>
        </template>
      </template>
      <div class="d-flex gap-2 align-items-center">
        <button
          class="btn btn-primary btn-sm"
          type="button"
          :disabled="
            !!running || !plan || !!plan.problem || (moveFiles && plan.free !== null && plan.free < plan.bytes)
          "
          @click="apply"
        >
          {{ moveFiles ? 'Move' : 'Switch library' }}
        </button>
        <button class="btn btn-outline-secondary btn-sm" type="button" :disabled="!!running" @click="cancel">
          Cancel
        </button>
        <span v-if="running" class="text-body-secondary">{{ running }}</span>
      </div>
    </div>
  </div>
</template>
