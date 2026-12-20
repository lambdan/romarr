<script setup lang="ts">
import { ask } from '../dialog'
import { onMounted, ref } from 'vue'
import { api, uploadBackup, type Backup, type BackupDetails, type Job } from '../api'
import { formatBytes, formatTime } from '../format'

const backups = ref<Backup[]>([])
const error = ref<string | null>(null)
const message = ref<string | null>(null)
const busy = ref(false)
const restoring = ref<BackupDetails | null>(null)
const paths = ref<Record<number, string>>({})
const confirmText = ref('')

async function load() {
  backups.value = await api.get<Backup[]>('/backups').catch(() => [])
}

async function backupNow() {
  busy.value = true
  error.value = message.value = null
  try {
    let job = await api.post<Job>('/backups', {})
    while (job.status === 'queued' || job.status === 'running') {
      await new Promise((r) => setTimeout(r, 1000))
      job = await api.get<Job>(`/jobs/${job.id}`)
    }
    if (job.status === 'failed') error.value = job.error
    else message.value = job.message
    await load()
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}

async function remove(b: Backup) {
  if (!await ask(`Delete ${b.name}?`)) return
  await api.delete(`/backups/${encodeURIComponent(b.name)}`)
  await load()
}

function startRestore(details: BackupDetails) {
  restoring.value = details
  paths.value = Object.fromEntries(details.libraries.map((l) => [l.id, l.path]))
  confirmText.value = ''
}

async function choose(b: Backup) {
  error.value = null
  try {
    startRestore(await api.get<BackupDetails>(`/backups/${encodeURIComponent(b.name)}/details`))
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function onUpload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  error.value = null
  try {
    startRestore(await uploadBackup(file))
    await load()
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function restore() {
  if (!restoring.value) return
  busy.value = true
  error.value = null
  try {
    await api.post('/backups/restore', { name: restoring.value.name, library_paths: paths.value })
    message.value = 'Restored. Every library is being scanned to check its files (see Activity).'
    restoring.value = null
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="card mt-4">
    <div class="card-body">
      <div class="d-flex flex-wrap gap-2 align-items-center mb-2">
        <h2 class="h5 mb-0 me-auto">Backups</h2>
        <button class="btn btn-sm btn-outline-secondary" type="button" :disabled="busy" @click="backupNow">Back up now</button>
        <label class="btn btn-sm btn-outline-secondary mb-0">
          Restore from a file…
          <input type="file" accept=".zip" class="visually-hidden" @change="onUpload" />
        </label>
      </div>
      <p class="small text-body-secondary">
        A backup holds romArr's database (romsets, games, which files you own, collections, settings, history), not the
        ROMs. To move to a new host: bring the backup, restore it, and point each library at its folder.
      </p>
      <div v-if="error" class="alert alert-danger py-2 small">{{ error }}</div>
      <div v-if="message" class="alert alert-success py-2 small">{{ message }}</div>

      <form v-if="restoring" class="border rounded p-3 mb-3" @submit.prevent="restore">
        <h3 class="h6">Restore {{ restoring.name }}</h3>
        <p class="small mb-2">
          Made {{ formatTime(restoring.created_at) }} by romArr {{ restoring.app_version }}:
          {{ (restoring.counts.games ?? 0).toLocaleString() }} games, {{ (restoring.counts.stored_files ?? 0).toLocaleString() }} files.
          <strong>Everything in romArr now is replaced.</strong>
        </p>
        <div v-for="lib in restoring.libraries" :key="lib.id" class="mb-2">
          <label :for="`lib-path-${lib.id}`" class="form-label small mb-1">Folder of library “{{ lib.name }}”</label>
          <input :id="`lib-path-${lib.id}`" v-model="paths[lib.id]" class="form-control form-control-sm font-monospace" required />
        </div>
        <label for="restore-confirm" class="form-label small">Type <code>restore</code> to confirm</label>
        <div class="d-flex gap-2">
          <input id="restore-confirm" v-model="confirmText" class="form-control form-control-sm w-auto" autocomplete="off" />
          <button class="btn btn-sm btn-danger" type="submit" :disabled="busy || confirmText !== 'restore'">Restore</button>
          <button class="btn btn-sm btn-outline-secondary" type="button" @click="restoring = null">Cancel</button>
        </div>
      </form>

      <div v-if="backups.length" class="table-responsive">
        <table class="table table-sm align-middle mb-0">
          <thead>
            <tr>
              <th scope="col">Backup</th>
              <th scope="col">Made</th>
              <th scope="col" class="text-end">Size</th>
              <th scope="col"><span class="visually-hidden">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="b in backups" :key="b.name">
              <th scope="row" class="fw-normal font-monospace small">{{ b.name }}</th>
              <td class="small">{{ formatTime(b.created_at) }}</td>
              <td class="text-end small">{{ formatBytes(b.size) }}</td>
              <td class="text-end text-nowrap">
                <a class="btn btn-sm btn-outline-secondary" :href="`/api/backups/${encodeURIComponent(b.name)}`" download>Download</a>
                <button class="btn btn-sm btn-outline-secondary ms-1" type="button" @click="choose(b)">Restore…</button>
                <button class="btn btn-sm btn-outline-danger ms-1" type="button" :aria-label="`Delete ${b.name}`" @click="remove(b)">Delete</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else class="small text-body-secondary mb-0">No backups yet.</p>
    </div>
  </section>
</template>
