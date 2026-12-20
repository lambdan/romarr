<script setup lang="ts">
import { ask } from '../dialog'
import { computed, onMounted, ref } from 'vue'
import { api, type ExportOptions, type GameCollection, type Romset, type SyncProfile } from '../api'
import { formatBytes, formatTime } from '../format'
import { browserSyncSupported, pickFolder, syncToFolder, type SyncProgress } from '../syncBrowser'

const profiles = ref<SyncProfile[] | null>(null)
const romsets = ref<Romset[]>([])
const collections = ref<GameCollection[]>([])
const error = ref<string | null>(null)
const supported = browserSyncSupported()
const running = ref<number | null>(null)
const progress = ref<SyncProgress | null>(null)

const defaults: ExportOptions = {
  one_g1r: false,
  format: 'raw',
  naming: 'no-intro',
  layout: 'flat',
  max_per_folder: 250,
  preset: 'default',
  system_folders: 'auto',
  include_bios: false,
  m3u: true,
  hardlinks: false,
}
const editing = ref<{ id: number | null; name: string; sourceKey: string; options: ExportOptions } | null>(null)

const origin = window.location.origin

async function load() {
  ;[profiles.value, romsets.value, collections.value] = await Promise.all([
    api.get<SyncProfile[]>('/sync'),
    api.get<Romset[]>('/romsets'),
    api.get<GameCollection[]>('/collections'),
  ])
}

function sourceName(p: SyncProfile) {
  if (p.source.romset_id) return romsets.value.find((r) => r.id === p.source.romset_id)?.name ?? 'Romset'
  return collections.value.find((c) => c.id === p.source.collection_id)?.name ?? 'Collection'
}

function edit(p: SyncProfile | null) {
  editing.value = p
    ? {
        id: p.id,
        name: p.name,
        sourceKey: p.source.romset_id ? `r:${p.source.romset_id}` : `c:${p.source.collection_id}`,
        options: { ...defaults, ...p.options },
      }
    : { id: null, name: '', sourceKey: '', options: { ...defaults } }
}

const editSource = computed(() => {
  const [kind, id] = (editing.value?.sourceKey ?? '').split(':')
  if (!id) return null
  return kind === 'r' ? { romset_id: Number(id) } : { collection_id: Number(id) }
})

async function save() {
  if (!editing.value || !editSource.value) return
  error.value = null
  const body = { name: editing.value.name, source: editSource.value, options: editing.value.options }
  try {
    if (editing.value.id === null) await api.post('/sync', body)
    else await api.put(`/sync/${editing.value.id}`, body)
    editing.value = null
    await load()
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function remove(p: SyncProfile) {
  if (!await ask(`Delete the sync profile "${p.name}"? Nothing on devices is touched.`)) return
  await api.delete(`/sync/${p.id}`)
  await load()
}

async function run(p: SyncProfile) {
  error.value = null
  let folder
  try {
    folder = await pickFolder()
  } catch {
    return // cancelled
  }
  running.value = p.id
  progress.value = null
  try {
    await syncToFolder(p.id, folder, (pr) => (progress.value = pr))
    await load()
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    running.value = null
  }
}

function command(p: SyncProfile) {
  return `python3 romarr-sync.py --server ${origin} --profile "${p.name}" /path/to/sdcard`
}

onMounted(load)
</script>

<template>
  <div class="d-flex flex-wrap gap-2 align-items-center mb-2">
    <h1 class="h3 mb-0 me-auto">Sync</h1>
    <button class="btn btn-primary" type="button" @click="edit(null)">New sync profile</button>
  </div>
  <p class="text-body-secondary small mb-4">
    Keep an SD card or a device's folder in step with a romset or collection: new games are copied, games you no
    longer want are removed. romArr keeps a list of what it wrote (<code>.romarr/manifest.json</code> on the card) and
    only ever replaces or deletes those files, and only while they're unchanged. Saves and your own files are never
    touched.
  </p>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>

  <form v-if="editing" class="card card-body mb-4" @submit.prevent="save">
    <h2 class="h5">{{ editing.id === null ? 'New sync profile' : `Edit ${editing.name}` }}</h2>
    <div class="row g-3">
      <div class="col-12 col-md-4">
        <label for="s-name" class="form-label small">Name</label>
        <input id="s-name" v-model="editing.name" class="form-control" required placeholder="Pocket SD card" />
      </div>
      <div class="col-12 col-md-4">
        <label for="s-source" class="form-label small">What</label>
        <select id="s-source" v-model="editing.sourceKey" class="form-select" required>
          <option value="" disabled>Choose a romset or collection</option>
          <optgroup label="Romsets">
            <option v-for="r in romsets" :key="`r${r.id}`" :value="`r:${r.id}`">{{ r.name }}</option>
          </optgroup>
          <optgroup v-if="collections.length" label="Collections">
            <option v-for="c in collections" :key="`c${c.id}`" :value="`c:${c.id}`">{{ c.name }}</option>
          </optgroup>
        </select>
      </div>
      <div class="col-12 col-md-4">
        <label for="s-preset" class="form-label small">For</label>
        <select id="s-preset" v-model="editing.options.preset" class="form-select">
          <option value="default">Anything</option>
          <option value="pocket">Analogue Pocket</option>
          <option value="retroarch">RetroArch</option>
        </select>
      </div>
      <div class="col-6 col-md-3">
        <label for="s-format" class="form-label small">Files</label>
        <select id="s-format" v-model="editing.options.format" class="form-select" :disabled="editing.options.preset === 'pocket'">
          <option value="raw">Uncompressed</option>
          <option value="as_stored">As stored (zip/CHD)</option>
        </select>
      </div>
      <div class="col-6 col-md-3">
        <label for="s-naming" class="form-label small">Names</label>
        <select id="s-naming" v-model="editing.options.naming" class="form-select">
          <option value="no-intro">No-Intro</option>
          <option value="goodset">GoodSet</option>
        </select>
      </div>
      <div class="col-6 col-md-3">
        <label for="s-layout" class="form-label small">Folders</label>
        <select id="s-layout" v-model="editing.options.layout" class="form-select">
          <option value="flat">All in one folder</option>
          <option value="alpha">A–Z folders</option>
          <option value="chunks">Max files per folder</option>
        </select>
      </div>
      <div v-if="editing.options.layout === 'chunks'" class="col-6 col-md-3">
        <label for="s-max" class="form-label small">Max per folder</label>
        <input id="s-max" v-model.number="editing.options.max_per_folder" type="number" min="10" class="form-control" />
      </div>
      <div class="col-12 d-flex flex-wrap gap-3">
        <div class="form-check">
          <input id="s-1g1r" v-model="editing.options.one_g1r" class="form-check-input" type="checkbox" />
          <label class="form-check-label" for="s-1g1r">One game, one ROM</label>
        </div>
        <div class="form-check">
          <input id="s-bios" v-model="editing.options.include_bios" class="form-check-input" type="checkbox" />
          <label class="form-check-label" for="s-bios">Include BIOS files</label>
        </div>
        <div class="form-check">
          <input id="s-m3u" v-model="editing.options.m3u" class="form-check-input" type="checkbox" />
          <label class="form-check-label" for="s-m3u">.m3u for multi-disc games</label>
        </div>
      </div>
    </div>
    <p class="small text-body-secondary mt-2 mb-2">Games stored as CHD are copied as CHD (most emulators read them).</p>
    <div class="d-flex gap-2">
      <button class="btn btn-primary" type="submit">Save</button>
      <button class="btn btn-outline-secondary" type="button" @click="editing = null">Cancel</button>
    </div>
  </form>

  <section v-for="p in profiles ?? []" :key="p.id" class="card mb-3">
    <div class="card-body">
      <div class="d-flex flex-wrap gap-2 align-items-center mb-2">
        <h2 class="h5 mb-0 me-auto">{{ p.name }}</h2>
        <button v-if="supported" class="btn btn-sm btn-primary" type="button" :disabled="running !== null" @click="run(p)">
          {{ running === p.id ? 'Syncing…' : 'Sync to a folder…' }}
        </button>
        <button class="btn btn-sm btn-outline-secondary" type="button" @click="edit(p)">Edit</button>
        <button class="btn btn-sm btn-outline-danger" type="button" @click="remove(p)">Delete</button>
      </div>
      <p class="small text-body-secondary mb-2">
        {{ sourceName(p) }} · {{ p.options.preset === 'pocket' ? 'Analogue Pocket' : p.options.preset === 'retroarch' ? 'RetroArch' : 'any device' }}
        <template v-if="p.options.one_g1r"> · 1G1R</template>
        · {{ p.last_synced_at ? `last synced ${formatTime(p.last_synced_at)}` : 'never synced' }}
      </p>
      <div v-if="running === p.id && progress" class="mb-2">
        <div class="progress" role="progressbar" :aria-valuenow="progress.total ? Math.round((progress.done / progress.total) * 100) : 0" aria-valuemin="0" aria-valuemax="100" aria-label="Sync progress">
          <div class="progress-bar" :style="{ width: `${progress.total ? (progress.done / progress.total) * 100 : 0}%` }"></div>
        </div>
        <div class="small text-body-secondary mt-1 text-break">
          {{ progress.phase === 'checking' ? 'Checking' : 'Copying' }} {{ progress.current }}
          <template v-if="progress.phase === 'copying'"> · {{ formatBytes(progress.done) }} of {{ formatBytes(progress.total) }}</template>
        </div>
      </div>
      <ul v-if="progress && running === null && progress.log.length" class="small list-unstyled mb-2">
        <li v-for="line in progress.log.slice(-10)" :key="line">{{ line }}</li>
      </ul>
      <details class="small">
        <summary>Sync from the command line (other browsers, MiSTer, handhelds)</summary>
        <p class="mt-2 mb-1">
          Download <a href="/api/sync/client/romarr-sync.py" download>romarr-sync.py</a> (needs only Python 3) and run:
        </p>
        <code class="d-block text-break">{{ command(p) }}</code>
        <p class="mt-1 mb-0 text-body-secondary">Add <code>--dry-run</code> to see what would change, and <code>--api-key</code> if romArr has a password.</p>
      </details>
    </div>
  </section>
  <p v-if="profiles && !profiles.length && !editing" class="text-body-secondary">No sync profiles yet.</p>
  <p v-if="!supported" class="small text-body-secondary">
    Syncing from this browser needs Chrome or Edge, opened on localhost or HTTPS (eg <code>tailscale serve</code>). The
    command line client works everywhere.
  </p>
</template>
