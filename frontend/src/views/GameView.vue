<script setup lang="ts">
import { ask } from '../dialog'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { api, type GameDetail, type Job } from '../api'
import { formatBytes } from '../format'

const route = useRoute()
const gameId = computed(() => Number(route.params.id))
const game = ref<GameDetail | null>(null)
const showCover = ref(true) // hidden when there's no cover art (or it's turned off)
const error = ref<string | null>(null)

async function load() {
  try {
    game.value = await api.get<GameDetail>(`/games/${gameId.value}`)
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
}

// CHD and RVZ discs can also be downloaded unpacked (eg an .iso for PS2 recompilations).
const unpackedLabel = computed(() => {
  const stored = game.value?.stored ?? []
  if (!stored.some((s) => s.format === 'chd' || s.format === 'rvz')) return null
  const files = stored.flatMap((s) => s.files.map((f) => f.toLowerCase()))
  if (files.some((f) => f.endsWith('.cue'))) return 'Download BIN/CUE'
  if (files.some((f) => f.endsWith('.gdi'))) return 'Download uncompressed'
  return 'Download ISO'
})
// Unpacking a big disc takes minutes, so it runs as a job: progress here, then a Save link.
// The job id is remembered per game, so leaving the page and coming back picks it up again.
const prepared = ref<Job | null>(null)
let prepareTimer: number | undefined
const prepareKey = () => `romarr-prepared-${gameId.value}`
const preparedUrl = computed(() =>
  prepared.value?.status === 'succeeded' ? `/api/games/${gameId.value}/prepared/${prepared.value.id}` : null,
)

async function followPrepared(jobId: number) {
  window.clearTimeout(prepareTimer)
  try {
    prepared.value = await api.get<Job>(`/jobs/${jobId}`)
  } catch {
    prepared.value = null // the job is gone (eg removed with the Activity history)
    localStorage.removeItem(prepareKey())
    return
  }
  const { status, finished_at } = prepared.value
  if (status === 'queued' || status === 'running') {
    prepareTimer = window.setTimeout(() => followPrepared(jobId), 1000)
  } else if (status !== 'succeeded' || Date.now() - Date.parse(finished_at ?? '') > 55 * 60 * 1000) {
    // Failed, cancelled, or removed by now (prepared files are kept for an hour).
    if (status === 'succeeded') prepared.value = null
    localStorage.removeItem(prepareKey())
  }
}

async function prepareDownload() {
  try {
    const job = await api.post<Job>(`/games/${gameId.value}/prepare-download`)
    localStorage.setItem(prepareKey(), String(job.id))
    await followPrepared(job.id)
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function cancelPrepare() {
  if (!prepared.value) return
  await api.post(`/jobs/${prepared.value.id}/cancel`).catch(() => undefined)
  await followPrepared(prepared.value.id)
}

function resumePrepared() {
  window.clearTimeout(prepareTimer)
  prepared.value = null
  const saved = Number(localStorage.getItem(prepareKey()))
  if (saved) followPrepared(saved)
}

onUnmounted(() => window.clearTimeout(prepareTimer))

const googleUrl = computed(() => `https://www.google.com/search?q=${encodeURIComponent(game.value?.name ?? '')}`)

const formatNames: Record<string, string> = { raw: 'Uncompressed', torrentzip: 'TorrentZip', chd: 'CHD', rvz: 'RVZ' }

async function deleteFiles() {
  if (!game.value) return
  if (!await ask(`Move the files of "${game.value.name}" to the recycle bin?`)) return
  try {
    game.value = await api.delete<GameDetail>(`/games/${gameId.value}/files`)
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function setWanted(wanted: boolean) {
  try {
    game.value = await api.patch<GameDetail>(`/games/${gameId.value}`, { wanted })
  } catch (e) {
    error.value = (e as Error).message
  }
}

function open() {
  load()
  resumePrepared()
}

watch(gameId, open)
onMounted(open)
</script>

<template>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>
  <template v-if="game">
    <div class="mb-1 small">
      <RouterLink :to="`/romsets/${game.romset.id}`">{{ game.romset.name }}</RouterLink> / {{ game.name }}
    </div>
    <div class="d-flex gap-3 align-items-start">
      <img
        v-if="showCover"
        :src="`/api/games/${game.id}/cover`"
        :alt="`Box art of ${game.name}`"
        class="rounded border flex-shrink-0"
        style="max-width: 160px; max-height: 220px"
        @error="showCover = false"
      />
      <h1 class="h3 mb-3">{{ game.name }}</h1>
    </div>

    <div class="d-flex flex-wrap gap-2 mb-3">
      <span v-if="game.owned" class="badge text-bg-success">Owned</span>
      <span v-else-if="game.stored.length" class="badge text-bg-info">Partly owned</span>
      <span v-else-if="game.countable && game.wanted && game.dat_status === 'present'" class="badge text-bg-warning">Missing</span>
      <span v-if="game.dat_status === 'removed'" class="badge text-bg-secondary">No longer in DAT</span>
      <span v-if="game.is_bios" class="badge text-bg-secondary">BIOS</span>
      <span v-if="!game.countable && !game.is_bios" class="badge text-bg-secondary">Not dumped yet</span>
      <span class="badge text-bg-dark border">{{ game.system.name }}</span>
      <span v-if="game.category" class="badge text-bg-dark border">{{ game.category }}</span>
    </div>

    <div class="d-flex flex-wrap gap-2 mb-3">
      <a v-if="game.owned" :href="`/api/games/${game.id}/download`" class="btn btn-primary" download>Download</a>
      <template v-if="game.owned && unpackedLabel">
        <a v-if="preparedUrl" :href="preparedUrl" class="btn btn-success" download>
          Save {{ unpackedLabel.replace('Download ', '') }}
          <span v-if="prepared?.result?.size" class="small">({{ formatBytes(prepared.result.size as number) }})</span>
        </a>
        <button
          v-else
          type="button"
          class="btn btn-outline-primary"
          :disabled="prepared?.status === 'queued' || prepared?.status === 'running'"
          title="Unpacks the CHD/RVZ first; a big disc takes a few minutes"
          @click="prepareDownload"
        >
          {{ unpackedLabel }}
        </button>
      </template>
      <a :href="googleUrl" class="btn btn-outline-secondary" target="_blank" rel="noreferrer">Google</a>
    </div>

    <div v-if="prepared && (prepared.status === 'queued' || prepared.status === 'running')" class="mb-3">
      <div class="d-flex justify-content-between align-items-center small mb-1">
        <span>{{ prepared.status === 'queued' ? 'Starting…' : prepared.message || 'Unpacking…' }}</span>
        <button type="button" class="btn btn-sm btn-link p-0" @click="cancelPrepare">Cancel</button>
      </div>
      <div
        class="progress"
        role="progressbar"
        aria-label="Unpacking"
        :aria-valuenow="Math.round((prepared.progress ?? 0) * 100)"
        aria-valuemin="0"
        aria-valuemax="100"
      >
        <div
          class="progress-bar progress-bar-striped progress-bar-animated"
          :style="{ width: `${Math.max(2, (prepared.progress ?? 0) * 100)}%` }"
        ></div>
      </div>
    </div>
    <div v-else-if="prepared?.status === 'succeeded'" class="small text-body-secondary mb-3">
      Ready. The unpacked file is kept for an hour.
    </div>
    <div v-else-if="prepared?.status === 'failed'" class="alert alert-danger py-2 small">
      Could not unpack: {{ prepared.error }}
    </div>

    <div class="form-check form-switch mb-3">
      <input
        id="wanted"
        class="form-check-input"
        type="checkbox"
        role="switch"
        :checked="game.wanted"
        @change="setWanted(($event.target as HTMLInputElement).checked)"
      />
      <label class="form-check-label" for="wanted">
        Wanted <span class="text-body-secondary small">(counts toward the romset's progress)</span>
      </label>
    </div>

    <dl class="row small mb-4">
      <template v-if="game.description && game.description !== game.name">
        <dt class="col-sm-2 fw-normal text-body-secondary">Description</dt>
        <dd class="col-sm-10">{{ game.description }}</dd>
      </template>
      <template v-if="game.clone_of">
        <dt class="col-sm-2 fw-normal text-body-secondary">Clone of</dt>
        <dd class="col-sm-10">
          <RouterLink v-if="game.clone_of_id" :to="`/games/${game.clone_of_id}`">{{ game.clone_of }}</RouterLink>
          <span v-else>{{ game.clone_of }}</span>
        </dd>
      </template>
    </dl>

    <div class="d-flex flex-wrap gap-2 align-items-center mb-2">
      <h2 class="h5 mb-0 me-auto">On disk</h2>
      <button v-if="game.stored.length" class="btn btn-sm btn-outline-danger" type="button" @click="deleteFiles">Delete files</button>
    </div>
    <p v-if="!game.stored.length" class="text-body-secondary small">
      Not in the library. <RouterLink to="/import">Import</RouterLink> it to add it.
    </p>
    <ul v-else class="list-group mb-4">
      <li v-for="s in game.stored" :key="s.id" class="list-group-item">
        <div class="font-monospace text-break">{{ s.path }}</div>
        <div class="small text-body-secondary">
          {{ formatNames[s.format] ?? s.format }} · {{ formatBytes(s.size) }}
          <template v-if="s.hardlinked"> · hardlinked (shared with another romset)</template>
          <template v-if="s.files.length > 1"> · {{ s.files.length }} files inside</template>
        </div>
      </li>
    </ul>

    <h2 class="h5">Files in this game</h2>
    <div class="table-responsive">
      <table class="table align-middle">
        <thead>
          <tr>
            <th scope="col">File (from the DAT)</th>
            <th scope="col" class="text-end">Size</th>
            <th scope="col">CRC32</th>
            <th scope="col">SHA-1</th>
            <th scope="col">Status</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in game.roms" :key="r.id">
            <th scope="row" class="fw-medium">{{ r.name }}</th>
            <td class="text-end text-nowrap">{{ formatBytes(r.size) }}</td>
            <td class="font-monospace text-body-secondary">{{ r.crc32 ?? '—' }}</td>
            <td class="font-monospace text-body-secondary text-break">{{ r.sha1 ?? r.md5 ?? '—' }}</td>
            <td>
              <span v-if="r.status === 'nodump'" class="text-body-secondary">Not dumped</span>
              <span v-else-if="game.missing_rom_ids.includes(r.id)" class="text-warning">Missing</span>
              <span v-else class="text-success-emphasis">Have</span>
              <span v-if="r.status === 'baddump'" class="text-warning"> · known bad dump</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>
</template>
