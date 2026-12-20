<script setup lang="ts">
import { ask } from '../dialog'
import BackupsCard from '../components/BackupsCard.vue'
import SecurityCard from '../components/SecurityCard.vue'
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

function addImportFolder() {
  settings.value?.import_folders.push({ path: '', after: 'leave', move_to: null, unmatched: 'leave', unmatched_to: null })
}

function removeImportFolder(i: number) {
  settings.value?.import_folders.splice(i, 1)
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

async function scanLibrary(library: Library) {
  try {
    await api.post(`/libraries/${library.id}/scan`, {})
    settingsMessage.value = { ok: true, text: `Scanning ${library.name}: see Activity` }
  } catch (e) {
    libraryError.value = (e as Error).message
  }
}

async function removeLibrary(library: Library) {
  if (!await ask(`Remove the library "${library.name}" from romArr? Files on disk are not touched.`)) return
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
                <button class="btn btn-sm btn-outline-secondary me-1" type="button" :title="`Adopt files put in ${lib.name}'s romset folders by hand`" @click="scanLibrary(lib)">Scan</button>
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

  <form v-if="settings" @submit.prevent="saveSettings">
    <section class="card mb-4">
      <div class="card-body">
        <h2 class="h5">Import folders</h2>
        <p class="text-body-secondary small">
          Folders romArr checks for new files. Files that match a game are imported. A file is only deleted or moved once
          everything in it is in the library; one that failed or couldn't be read always stays.
        </p>
        <div v-for="(folder, i) in settings.import_folders" :key="i" class="border rounded p-2 mb-2">
          <div class="row g-2 align-items-end">
            <div class="col">
              <label :for="`if-path-${i}`" class="form-label small">Path inside the container</label>
              <input :id="`if-path-${i}`" v-model="folder.path" class="form-control font-monospace" placeholder="/import" required />
            </div>
            <div class="col-auto">
              <button class="btn btn-outline-danger" type="button" :aria-label="`Remove import folder ${folder.path}`" @click="removeImportFolder(i)">Remove</button>
            </div>
          </div>
          <div class="row g-2 align-items-end mt-0">
            <div class="col-12 col-md-6 col-xl-3">
              <label :for="`if-after-${i}`" class="form-label small">Imported files</label>
              <select :id="`if-after-${i}`" v-model="folder.after" class="form-select">
                <option value="leave">Leave them</option>
                <option value="move">Move to a folder</option>
                <option value="delete">Delete</option>
              </select>
            </div>
            <div class="col-12 col-md-6 col-xl-3">
              <template v-if="folder.after === 'move'">
                <label :for="`if-move-${i}`" class="form-label small">Move to</label>
                <input :id="`if-move-${i}`" v-model="folder.move_to" class="form-control font-monospace" :placeholder="`${folder.path || '/import'}/imported`" />
              </template>
            </div>
            <div class="col-12 col-md-6 col-xl-3">
              <label :for="`if-unmatched-${i}`" class="form-label small">Files that match no game</label>
              <select :id="`if-unmatched-${i}`" v-model="folder.unmatched" class="form-select">
                <option value="leave">Leave them (listed in Unmatched)</option>
                <option value="move">Move to a folder</option>
                <option value="delete">Delete</option>
              </select>
            </div>
            <div class="col-12 col-md-6 col-xl-3">
              <template v-if="folder.unmatched === 'move'">
                <label :for="`if-unmatched-to-${i}`" class="form-label small">Move to</label>
                <input :id="`if-unmatched-to-${i}`" v-model="folder.unmatched_to" class="form-control font-monospace" :placeholder="`${folder.path || '/import'}/unmatched`" />
              </template>
            </div>
          </div>
        </div>
        <div class="row g-2 align-items-end mt-1">
          <div class="col-auto">
            <button class="btn btn-outline-secondary btn-sm" type="button" @click="addImportFolder">+ Add import folder</button>
          </div>
          <div class="col-12 col-md-3 ms-md-auto">
            <label for="scan-minutes" class="form-label small">Check every (minutes)</label>
            <input id="scan-minutes" v-model.number="settings.import_scan_minutes" type="number" min="1" max="1440" class="form-control" />
          </div>
        </div>
      </div>
    </section>

    <section class="card mb-4">
      <div class="card-body">
        <h2 class="h5">Files and jobs</h2>
        <div class="row g-3">
          <div class="col-12 col-md-4">
            <label for="regions" class="form-label small">1G1R: preferred regions, best first</label>
            <input id="regions" class="form-control" :value="settings.region_priority.join(', ')" aria-describedby="regions-help"
              @change="settings.region_priority = ($event.target as HTMLInputElement).value.split(',').map((s) => s.trim()).filter(Boolean)" />
            <div id="regions-help" class="form-text">As written in No-Intro names, eg USA, World, Europe, Japan</div>
          </div>
          <div class="col-12 col-md-4">
            <label for="languages" class="form-label small">1G1R: preferred languages</label>
            <input id="languages" class="form-control" :value="settings.language_priority.join(', ')" aria-describedby="languages-help"
              @change="settings.language_priority = ($event.target as HTMLInputElement).value.split(',').map((s) => s.trim()).filter(Boolean)" />
            <div id="languages-help" class="form-text">Two-letter codes, eg En, Fr</div>
          </div>
          <div class="col-12 col-md-4">
            <label for="recycle-days" class="form-label small">Keep deleted files in the recycle bin for (days)</label>
            <input id="recycle-days" v-model.number="settings.recycle_bin_days" type="number" min="0" max="365" class="form-control" aria-describedby="recycle-help" />
            <div id="recycle-help" class="form-text">Each library has its own <code>.romarr-recycle</code> folder. 0 keeps files forever.</div>
          </div>
          <div class="col-12 col-md-4">
            <label for="verify-days" class="form-label small">Bitrot check: files are due after (days)</label>
            <input id="verify-days" v-model.number="settings.verify_interval_days" type="number" min="0" max="3650" class="form-control" aria-describedby="verify-help" />
            <div id="verify-help" class="form-text">0 turns the background check off; "Check files" on a romset still works.</div>
          </div>
          <div class="col-12 col-md-4">
            <label for="verify-minutes" class="form-label small">Check a batch of due files every (minutes)</label>
            <input id="verify-minutes" v-model.number="settings.verify_every_minutes" type="number" min="1" max="1440" class="form-control" aria-describedby="verify-minutes-help" />
            <div id="verify-minutes-help" class="form-text">Up to 100 random files or 1 GB each time (one big disc image counts alone): a steady trickle instead of bursts.</div>
          </div>
          <div class="col-12 col-md-4">
            <label for="backup-keep" class="form-label small">Daily database backups to keep</label>
            <input id="backup-keep" v-model.number="settings.backup_keep" type="number" min="0" max="365" class="form-control" aria-describedby="backup-help" />
            <div id="backup-help" class="form-text">In <code>/config/backups</code>. 0 turns daily backups off.</div>
          </div>
          <div class="col-12 col-md-4">
            <div class="form-check mt-md-4">
              <input id="covers-online" v-model="settings.cover_art_online" class="form-check-input" type="checkbox" aria-describedby="covers-help" />
              <label class="form-check-label small" for="covers-online">Fetch cover art from libretro-thumbnails</label>
            </div>
            <div id="covers-help" class="form-text">Needs internet. Images are cached in <code>/config/covers</code>.</div>
          </div>
          <div class="col-12 col-md-4">
            <label for="covers-folder" class="form-label small">Local libretro-thumbnails folder (optional)</label>
            <input id="covers-folder" v-model.trim="settings.cover_art_folder" class="form-control font-monospace" placeholder="/thumbnails" aria-describedby="covers-folder-help" />
            <div id="covers-folder-help" class="form-text">Folders named like <code>Nintendo - Game Boy Advance/Named_Boxarts</code>, used first, offline.</div>
          </div>
          <div class="col-12 col-md-4">
            <label for="concurrency" class="form-label small">Jobs that run at the same time</label>
            <input id="concurrency" v-model.number="settings.worker_concurrency" type="number" min="1" max="16" class="form-control" />
          </div>
        </div>
      </div>
    </section>

    <div class="d-flex gap-3 align-items-center">
      <button class="btn btn-primary" type="submit">Save settings</button>
      <span v-if="settingsMessage" class="small" :class="settingsMessage.ok ? 'text-success-emphasis' : 'text-danger-emphasis'">
        {{ settingsMessage.text }}
      </span>
    </div>
  </form>
  <SecurityCard />
  <BackupsCard />
</template>
