<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { api, uploadDat, type Job, type Library, type Romset } from '../api'

interface SystemRef {
  id: number
  name: string
}

const router = useRouter()
const libraries = ref<Library[]>([])
const systems = ref<SystemRef[]>([])
const error = ref<string | null>(null)

// Import a DAT
const file = ref<File | null>(null)
const datLibrary = ref<number | null>(null)
const uploading = ref(false)
const job = ref<Job | null>(null)
let timer: number | undefined

const imported = computed(
  () => (job.value?.result?.imported as { romset_id: number; romset_name: string; created: boolean }[] | undefined) ?? [],
)
const failed = computed(() => (job.value?.result?.errors as { file: string; error: string }[] | undefined) ?? [])

function onFile(event: Event) {
  file.value = (event.target as HTMLInputElement).files?.[0] ?? null
}

async function pollJob() {
  if (!job.value) return
  job.value = await api.get<Job>(`/jobs/${job.value.id}`)
  if (job.value.status === 'queued' || job.value.status === 'running') {
    timer = window.setTimeout(pollJob, 1000)
  }
}

async function upload() {
  if (!file.value) return
  uploading.value = true
  error.value = null
  try {
    job.value = await uploadDat(file.value, datLibrary.value)
    await pollJob()
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    uploading.value = false
  }
}

// Custom romset
const custom = ref({ name: '', library_id: null as number | null, system_id: null as number | null, system_name: '' })
const creating = ref(false)

async function createCustom() {
  creating.value = true
  error.value = null
  try {
    const body =
      custom.value.system_id !== null
        ? { name: custom.value.name, library_id: custom.value.library_id, system_id: custom.value.system_id }
        : { name: custom.value.name, library_id: custom.value.library_id, system_name: custom.value.system_name }
    const romset = await api.post<Romset>('/romsets', body)
    router.push(`/romsets/${romset.id}`)
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    creating.value = false
  }
}

onMounted(async () => {
  try {
    ;[libraries.value, systems.value] = await Promise.all([
      api.get<Library[]>('/libraries'),
      api.get<SystemRef[]>('/systems'),
    ])
    const first = libraries.value[0]?.id ?? null
    datLibrary.value = first
    custom.value.library_id = first
  } catch (e) {
    error.value = (e as Error).message
  }
})
onUnmounted(() => window.clearTimeout(timer))
</script>

<template>
  <div class="mb-1 small"><RouterLink to="/">Overview</RouterLink> / Add romset</div>
  <h1 class="h3 mb-4">Add romset</h1>

  <div v-if="error" class="alert alert-danger">{{ error }}</div>
  <div v-if="libraries.length === 0" class="alert alert-info">
    Add a library in <RouterLink to="/settings">Settings</RouterLink> first: romsets are stored in one.
  </div>

  <section class="card mb-4">
    <div class="card-body">
      <h2 class="h5">Import a DAT</h2>
      <p class="small text-body-secondary">
        A No-Intro or Redump DAT (<code>.dat</code> or <code>.xml</code>), or a <code>.zip</code> of
        many, like the No-Intro daily pack. A DAT for a romset you already have updates it: renamed
        games are followed, and games dropped from the DAT are kept and marked.
      </p>
      <form class="row g-2 align-items-end" @submit.prevent="upload">
        <div class="col-12 col-md">
          <label for="dat-file" class="form-label small">DAT file</label>
          <input id="dat-file" class="form-control" type="file" accept=".dat,.xml,.zip" required @change="onFile" />
        </div>
        <div class="col-12 col-md-3">
          <label for="dat-library" class="form-label small">Library for new romsets</label>
          <select id="dat-library" v-model="datLibrary" class="form-select">
            <option v-for="lib in libraries" :key="lib.id" :value="lib.id">{{ lib.name }} ({{ lib.path }})</option>
          </select>
        </div>
        <div class="col-12 col-md-auto">
          <button class="btn btn-primary w-100" type="submit" :disabled="uploading || !file">Import</button>
        </div>
      </form>

      <div v-if="job" class="mt-3">
        <div v-if="job.status === 'queued' || job.status === 'running'" class="d-flex align-items-center gap-2">
          <div class="spinner-border spinner-border-sm" aria-hidden="true"></div>
          <span>{{ job.message ?? 'Waiting to start…' }}</span>
        </div>
        <div v-else-if="job.status === 'failed'" class="alert alert-danger mb-0">{{ job.error }}</div>
        <div v-else-if="job.status === 'succeeded'" class="alert alert-success mb-0">
          Imported:
          <span v-for="(r, i) in imported" :key="r.romset_id">
            <RouterLink :to="`/romsets/${r.romset_id}`">{{ r.romset_name }}</RouterLink>
            ({{ r.created ? 'new' : 'updated' }}){{ i < imported.length - 1 ? ', ' : '' }}
          </span>
          <div v-for="f in failed" :key="f.file" class="text-danger-emphasis small mt-1">{{ f.file }}: {{ f.error }}</div>
        </div>
      </div>
    </div>
  </section>

  <section class="card">
    <div class="card-body">
      <h2 class="h5">Custom romset</h2>
      <p class="small text-body-secondary">For games no DAT lists: hacks, translations, homebrew.</p>
      <form class="row g-2 align-items-end" @submit.prevent="createCustom">
        <div class="col-12 col-md-4">
          <label for="custom-name" class="form-label small">Name</label>
          <input id="custom-name" v-model="custom.name" class="form-control" placeholder="GBA Hacks & Translations" required />
        </div>
        <div class="col-12 col-md-3">
          <label for="custom-system" class="form-label small">System</label>
          <select id="custom-system" v-model="custom.system_id" class="form-select">
            <option v-for="s in systems" :key="s.id" :value="s.id">{{ s.name }}</option>
            <option :value="null">New system…</option>
          </select>
        </div>
        <div v-if="custom.system_id === null" class="col-12 col-md-3">
          <label for="custom-system-name" class="form-label small">New system name</label>
          <input id="custom-system-name" v-model="custom.system_name" class="form-control" placeholder="Nintendo - Game Boy Advance" required />
        </div>
        <div class="col-12 col-md-2">
          <label for="custom-library" class="form-label small">Library</label>
          <select id="custom-library" v-model="custom.library_id" class="form-select" required>
            <option v-for="lib in libraries" :key="lib.id" :value="lib.id">{{ lib.name }}</option>
          </select>
        </div>
        <div class="col-12 col-md-auto">
          <button class="btn btn-primary w-100" type="submit" :disabled="creating">Create</button>
        </div>
      </form>
    </div>
  </section>
</template>
