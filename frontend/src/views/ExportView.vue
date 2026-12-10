<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import {
  api,
  exportSpec,
  type ExportOptions,
  type ExportPreview,
  type ExportSource,
  type GameCollection,
  type Job,
  type Romset,
} from '../api'
import { debounce } from '../debounce'
import { formatBytes } from '../format'

const route = useRoute()
const romsets = ref<Romset[]>([])
const collections = ref<GameCollection[]>([])
const sourceKey = ref('') // "r:1" or "c:2"
const options = ref<ExportOptions>({
  one_g1r: false,
  format: 'as_stored',
  naming: 'no-intro',
  layout: 'flat',
  max_per_folder: 250,
  preset: 'default',
  system_folders: 'auto',
  include_bios: false,
  m3u: true,
  hardlinks: true,
})
const preview = ref<ExportPreview | null>(null)
const downloadPreview = ref<ExportPreview | null>(null)
const error = ref<string | null>(null)
const destination = ref('')
const job = ref<Job | null>(null)
let timer: number | undefined

const source = computed<ExportSource | null>(() => {
  const [kind, id] = sourceKey.value.split(':')
  if (!id) return null
  return kind === 'r' ? { romset_id: Number(id) } : { collection_id: Number(id) }
})
const sourceName = computed(() => {
  const s = source.value
  if (!s) return ''
  return s.romset_id
    ? (romsets.value.find((r) => r.id === s.romset_id)?.name ?? '')
    : (collections.value.find((c) => c.id === s.collection_id)?.name ?? '')
})
const downloadUrl = computed(() =>
  source.value ? `/api/exports/download?spec=${exportSpec(source.value, options.value)}` : '#',
)
const running = computed(() => job.value && (job.value.status === 'queued' || job.value.status === 'running'))

const refresh = debounce(async () => {
  if (!source.value) return
  try {
    const body = { source: source.value, options: options.value }
    ;[preview.value, downloadPreview.value] = await Promise.all([
      api.post<ExportPreview>('/exports/preview', body),
      api.post<ExportPreview>('/exports/preview', { ...body, download: true }),
    ])
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
}, 300)

watch([source, options], refresh, { deep: true })
watch(sourceName, (name) => {
  if (name) destination.value = `/export/${name.replace(/[/\\:*?"<>|]/g, '_')}`
})

async function pollJob() {
  if (!job.value) return
  job.value = await api.get<Job>(`/jobs/${job.value.id}`)
  if (running.value) timer = window.setTimeout(pollJob, 1000)
}

async function exportToFolder() {
  if (!source.value) return
  try {
    job.value = await api.post<Job>('/exports/folder', {
      source: source.value,
      options: options.value,
      destination: destination.value,
    })
    await pollJob()
  } catch (e) {
    error.value = (e as Error).message
  }
}

onMounted(async () => {
  ;[romsets.value, collections.value] = await Promise.all([
    api.get<Romset[]>('/romsets'),
    api.get<GameCollection[]>('/collections'),
  ])
  if (route.query.romset) sourceKey.value = `r:${route.query.romset}`
  else if (route.query.collection) sourceKey.value = `c:${route.query.collection}`
})
onUnmounted(() => window.clearTimeout(timer))
</script>

<template>
  <h1 class="h3 mb-4">Export</h1>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>

  <section class="card mb-4">
    <div class="card-body">
      <div class="row g-3">
        <div class="col-12 col-md-6">
          <label for="x-source" class="form-label small">What</label>
          <select id="x-source" v-model="sourceKey" class="form-select">
            <option value="" disabled>Choose a romset or collection</option>
            <optgroup label="Romsets">
              <option v-for="r in romsets" :key="`r${r.id}`" :value="`r:${r.id}`">{{ r.name }}</option>
            </optgroup>
            <optgroup v-if="collections.length" label="Collections">
              <option v-for="c in collections" :key="`c${c.id}`" :value="`c:${c.id}`">{{ c.name }}</option>
            </optgroup>
          </select>
        </div>
        <div class="col-12 col-md-6">
          <label for="x-preset" class="form-label small">For</label>
          <select id="x-preset" v-model="options.preset" class="form-select">
            <option value="default">Anything (folders as chosen below)</option>
            <option value="pocket">Analogue Pocket (Assets/&lt;platform&gt;/common, uncompressed)</option>
            <option value="retroarch">RetroArch (roms/&lt;system&gt;, BIOS files in system/)</option>
          </select>
        </div>
        <div class="col-6 col-md-3">
          <label for="x-format" class="form-label small">Files</label>
          <select id="x-format" v-model="options.format" class="form-select" :disabled="options.preset === 'pocket'">
            <option value="as_stored">As stored (zip/CHD)</option>
            <option value="raw">Uncompressed</option>
            <option value="zip">Zip per game</option>
            <option value="7z">7z per game</option>
          </select>
        </div>
        <div class="col-6 col-md-3">
          <label for="x-naming" class="form-label small">Names</label>
          <select id="x-naming" v-model="options.naming" class="form-select">
            <option value="no-intro">No-Intro (Game (USA).gba)</option>
            <option value="goodset">GoodSet (Game (U) [!].gba)</option>
          </select>
        </div>
        <div class="col-6 col-md-3">
          <label for="x-layout" class="form-label small">Folders</label>
          <select id="x-layout" v-model="options.layout" class="form-select">
            <option value="flat">All in one folder</option>
            <option value="alpha">A–Z folders</option>
            <option value="chunks">Max files per folder</option>
          </select>
        </div>
        <div v-if="options.layout === 'chunks'" class="col-6 col-md-3">
          <label for="x-max" class="form-label small">Max per folder</label>
          <input id="x-max" v-model.number="options.max_per_folder" type="number" min="10" class="form-control" />
        </div>
        <div v-else class="col-6 col-md-3">
          <label for="x-sys" class="form-label small">Folder per system</label>
          <select id="x-sys" v-model="options.system_folders" class="form-select" :disabled="options.preset !== 'default'">
            <option value="auto">When there are several</option>
            <option value="always">Always</option>
            <option value="never">Never</option>
          </select>
        </div>
        <div class="col-12 d-flex flex-wrap gap-3">
          <div class="form-check">
            <input id="x-1g1r" v-model="options.one_g1r" class="form-check-input" type="checkbox" />
            <label class="form-check-label" for="x-1g1r">One game, one ROM</label>
          </div>
          <div class="form-check">
            <input id="x-bios" v-model="options.include_bios" class="form-check-input" type="checkbox" />
            <label class="form-check-label" for="x-bios">Include BIOS files</label>
          </div>
          <div class="form-check">
            <input id="x-m3u" v-model="options.m3u" class="form-check-input" type="checkbox" />
            <label class="form-check-label" for="x-m3u">.m3u playlists for multi-disc games</label>
          </div>
        </div>
      </div>
    </div>
  </section>

  <template v-if="source && preview">
    <div class="row g-3 mb-4">
      <div class="col-12 col-lg-6">
        <section class="card h-100">
          <div class="card-body">
            <h2 class="h5">Download in the browser</h2>
            <p class="small text-body-secondary">
              One zip, streamed: {{ downloadPreview?.files.toLocaleString() }} files,
              {{ formatBytes(downloadPreview?.total_bytes ?? 0) }}. Fine for a handful of games; for whole sets
              use a folder.
            </p>
            <a class="btn btn-primary" :class="{ disabled: !downloadPreview?.files }" :href="downloadUrl" download>Download zip</a>
            <p v-for="w in downloadPreview?.warnings.filter((w) => !preview!.warnings.includes(w))" :key="w" class="small text-warning mt-2 mb-0">{{ w }}</p>
          </div>
        </section>
      </div>
      <div class="col-12 col-lg-6">
        <section class="card h-100">
          <div class="card-body">
            <h2 class="h5">Export to a folder</h2>
            <form class="d-flex flex-wrap gap-2" @submit.prevent="exportToFolder">
              <label for="x-dest" class="visually-hidden">Folder inside the container</label>
              <input id="x-dest" v-model="destination" class="form-control font-monospace flex-grow-1" style="flex-basis: 200px" required />
              <button class="btn btn-primary" type="submit" :disabled="!!running || !preview.files">Export</button>
            </form>
            <div class="form-check mt-2">
              <input id="x-links" v-model="options.hardlinks" class="form-check-input" type="checkbox" />
              <label class="form-check-label small" for="x-links">Hardlink files that don't change (instant, no extra space, same volume only)</label>
            </div>
            <p class="small text-body-secondary mt-2 mb-0">Exporting again only writes what changed.</p>
            <div v-if="job" class="mt-2 small">
              <span v-if="running">{{ job.message ?? 'Waiting…' }} <template v-if="job.progress != null">{{ Math.round(job.progress * 100) }}%</template></span>
              <span v-else-if="job.status === 'succeeded'" class="text-success-emphasis">{{ job.message }}</span>
              <span v-else class="text-danger-emphasis">{{ job.error }}</span>
            </div>
          </div>
        </section>
      </div>
    </div>

    <h2 class="h5">Preview</h2>
    <p class="small text-body-secondary">
      {{ preview.games.toLocaleString() }} games, {{ preview.files.toLocaleString() }} files,
      {{ preview.sizes_known ? '' : 'about ' }}{{ formatBytes(preview.total_bytes) }}
      <template v-if="preview.missing"> · {{ preview.missing.toLocaleString() }} selected games aren't owned and are left out</template>
    </p>
    <div v-for="w in preview.warnings" :key="w" class="alert alert-warning py-2 small">{{ w }}</div>
    <ul class="list-unstyled font-monospace small mb-1">
      <li v-for="e in preview.entries" :key="e.path" class="text-break">
        {{ e.path }} <span class="text-body-secondary">{{ e.size != null ? formatBytes(e.size) : '' }}</span>
      </li>
    </ul>
    <p v-if="preview.files > preview.entries.length" class="small text-body-secondary">
      …and {{ (preview.files - preview.entries.length).toLocaleString() }} more
    </p>
  </template>
  <p v-else-if="!source" class="text-body-secondary">
    Choose what to export. Collections are made on the <RouterLink to="/collections">Collections</RouterLink> page.
  </p>
</template>
