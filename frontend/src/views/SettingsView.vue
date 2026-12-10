<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api, type AppSettings, type Library } from '../api'
import { formatBytes } from '../format'

const settings = ref<AppSettings | null>(null)
const settingsMessage = ref<{ ok: boolean; text: string } | null>(null)

const libraries = ref<Library[]>([])
const libraryError = ref<string | null>(null)
const newLibrary = ref({ name: '', path: '' })
const adding = ref(false)

async function loadLibraries() {
  libraries.value = await api.get<Library[]>('/libraries')
}

async function saveSettings() {
  if (!settings.value) return
  try {
    settings.value = await api.put<AppSettings>('/settings', settings.value)
    settingsMessage.value = { ok: true, text: 'Saved' }
  } catch (e) {
    settingsMessage.value = { ok: false, text: (e as Error).message }
  }
}

async function addLibrary() {
  adding.value = true
  libraryError.value = null
  try {
    await api.post('/libraries', newLibrary.value)
    newLibrary.value = { name: '', path: '' }
    await loadLibraries()
  } catch (e) {
    libraryError.value = (e as Error).message
  } finally {
    adding.value = false
  }
}

async function removeLibrary(library: Library) {
  if (!confirm(`Remove the library "${library.name}" from romArr? Files on disk are not touched.`)) return
  try {
    await api.delete(`/libraries/${library.id}`)
    await loadLibraries()
  } catch (e) {
    libraryError.value = (e as Error).message
  }
}

onMounted(async () => {
  try {
    ;[settings.value] = await Promise.all([api.get<AppSettings>('/settings'), loadLibraries()])
  } catch (e) {
    libraryError.value = (e as Error).message
  }
})
</script>

<template>
  <h1 class="h3 mb-4">Settings</h1>

  <section class="card mb-4">
    <div class="card-body">
      <h2 class="h5">Libraries</h2>
      <p class="text-body-secondary small">
        Folders mounted into the container where romsets are stored. romArr tests whether hardlinks
        work in each one; where they don't, it copies files instead.
      </p>

      <div v-if="libraryError" class="alert alert-danger">{{ libraryError }}</div>

      <div v-if="libraries.length" class="table-responsive">
        <table class="table align-middle">
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Path</th>
              <th scope="col">Status</th>
              <th scope="col">Hardlinks</th>
              <th scope="col">Free space</th>
              <th scope="col"><span class="visually-hidden">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="lib in libraries" :key="lib.id">
              <th scope="row" class="fw-medium">{{ lib.name }}</th>
              <td class="font-monospace">{{ lib.path }}</td>
              <td>
                <span v-if="!lib.check.exists" class="text-danger-emphasis">Folder missing</span>
                <span v-else-if="!lib.check.writable" class="text-danger-emphasis">Not writable</span>
                <span v-else class="text-success-emphasis">OK</span>
              </td>
              <td>
                <span v-if="lib.check.hardlinks === true" class="text-success-emphasis">Work</span>
                <span v-else-if="lib.check.hardlinks === false" class="text-warning">Don't work: copies</span>
                <span v-else class="text-body-secondary">—</span>
              </td>
              <td>{{ formatBytes(lib.check.free_bytes) }}</td>
              <td class="text-end">
                <button class="btn btn-sm btn-outline-danger" type="button" @click="removeLibrary(lib)">Remove</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <form class="row g-2 align-items-end" @submit.prevent="addLibrary">
        <div class="col-12 col-md-3">
          <label for="lib-name" class="form-label small">Name</label>
          <input id="lib-name" v-model="newLibrary.name" class="form-control" placeholder="Retro" required />
        </div>
        <div class="col-12 col-md">
          <label for="lib-path" class="form-label small">Path inside the container</label>
          <input id="lib-path" v-model="newLibrary.path" class="form-control font-monospace" placeholder="/roms" required />
        </div>
        <div class="col-12 col-md-auto">
          <button class="btn btn-primary w-100" type="submit" :disabled="adding">Add library</button>
        </div>
      </form>
    </div>
  </section>

  <section v-if="settings" class="card">
    <div class="card-body">
      <h2 class="h5">Background jobs</h2>
      <form class="row g-2 align-items-end" @submit.prevent="saveSettings">
        <div class="col-12 col-md-4">
          <label for="concurrency" class="form-label small">Jobs that run at the same time</label>
          <input id="concurrency" v-model.number="settings.worker_concurrency" type="number" min="1" max="16" class="form-control" />
        </div>
        <div class="col-12 col-md-auto">
          <button class="btn btn-primary" type="submit">Save</button>
        </div>
        <div v-if="settingsMessage" class="col-12 small" :class="settingsMessage.ok ? 'text-success-emphasis' : 'text-danger-emphasis'">
          {{ settingsMessage.text }}
        </div>
      </form>
    </div>
  </section>
</template>
