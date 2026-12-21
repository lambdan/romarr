<script setup lang="ts">
import { ask, askText } from '../dialog'
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { api, type GameCollection, type GameFilter, type GamePage, type Job, type Romset, type StorageFormat } from '../api'
import RomsetLibrary from '../components/RomsetLibrary.vue'
import RomsetMaintenance from '../components/RomsetMaintenance.vue'
import RomsetProgress from '../components/RomsetProgress.vue'
import { debounce } from '../debounce'
import { formatBytes, formatTime } from '../format'

const PAGE_SIZE = 100

const route = useRoute()
const router = useRouter()
const romsetId = computed(() => Number(route.params.id))

const romset = ref<Romset | null>(null)
const page = ref<GamePage | null>(null)
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const filter = ref<GameFilter>('all')
const query = ref('')
const offset = ref(0)
const selected = ref(new Set<number>())
const busy = ref(false)

const filters = computed(() => {
  const c = romset.value?.counts
  return [
    { key: 'all' as const, label: 'All', count: null },
    { key: 'missing' as const, label: 'Missing', count: c?.missing },
    { key: 'owned' as const, label: 'Owned', count: c?.owned },
    { key: 'unwanted' as const, label: 'Not wanted', count: c?.unwanted },
    { key: 'removed' as const, label: 'No longer in DAT', count: c?.removed },
    { key: 'bios' as const, label: 'BIOS', count: c?.bios },
  ].filter((f) => !['removed', 'bios'].includes(f.key) || (f.count ?? 0) > 0 || f.key === filter.value)
})
const allOnPageSelected = computed(
  () => !!page.value?.items.length && page.value.items.every((g) => selected.value.has(g.id)),
)
const percent = computed(() => {
  const c = romset.value?.counts
  return c && c.wanted ? Math.floor((c.owned / c.wanted) * 100) : 0
})

async function loadRomset() {
  romset.value = await api.get<Romset>(`/romsets/${romsetId.value}`)
}

async function loadGames() {
  const params = new URLSearchParams({
    filter: filter.value,
    limit: String(PAGE_SIZE),
    offset: String(offset.value),
  })
  if (query.value.trim()) params.set('q', query.value.trim())
  page.value = await api.get<GamePage>(`/romsets/${romsetId.value}/games?${params}`)
}

async function reload() {
  try {
    await Promise.all([loadRomset(), loadGames()])
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
}

const searchChanged = debounce(() => {
  offset.value = 0
  selected.value = new Set()
  loadGames().catch((e) => (error.value = e.message))
}, 250)

function setFilter(f: GameFilter) {
  filter.value = f
  offset.value = 0
  selected.value = new Set()
  loadGames().catch((e) => (error.value = e.message))
}

function go(delta: number) {
  offset.value = Math.max(0, offset.value + delta * PAGE_SIZE)
  loadGames().catch((e) => (error.value = e.message))
}

function toggle(id: number) {
  const s = new Set(selected.value)
  if (s.has(id)) s.delete(id)
  else s.add(id)
  selected.value = s
}

function toggleAll() {
  const s = new Set(selected.value)
  for (const g of page.value?.items ?? []) {
    if (allOnPageSelected.value) s.delete(g.id)
    else s.add(g.id)
  }
  selected.value = s
}

async function setWanted(wanted: boolean, scope: 'selected' | 'matching') {
  busy.value = true
  try {
    const body =
      scope === 'selected'
        ? { wanted, game_ids: [...selected.value] }
        : { wanted, filter: filter.value, q: query.value.trim() || null }
    await api.post(`/romsets/${romsetId.value}/wanted`, body)
    selected.value = new Set()
    await reload()
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}

const formats: { value: StorageFormat; label: string }[] = [
  { value: 'auto', label: 'Automatic (TorrentZip for carts, CHD for CDs, RVZ for GameCube/Wii)' },
  { value: 'torrentzip', label: 'TorrentZip' },
  { value: 'chd', label: 'CHD (disc images)' },
  { value: 'rvz', label: 'RVZ (GameCube/Wii, needs dolphin-tool)' },
  { value: 'raw', label: 'Uncompressed' },
]

async function setFormat(event: Event) {
  const storage_format = (event.target as HTMLSelectElement).value as StorageFormat
  try {
    romset.value = await api.patch<Romset>(`/romsets/${romsetId.value}`, { storage_format })
  } catch (e) {
    error.value = (e as Error).message
  }
}

const running = ref<'scan' | 'verify' | 'cues' | null>(null)
const collections = ref<GameCollection[]>([])
const manualCollections = computed(() => collections.value.filter((c) => c.kind === 'manual'))

async function addToCollection(event: Event) {
  const select = event.target as HTMLSelectElement
  let id: number | null = select.value === 'new' ? null : Number(select.value)
  select.value = ''
  try {
    if (id === null) {
      const name = await askText('Name of the new collection')
      if (!name) return
      id = (await api.post<GameCollection>('/collections', { name })).id
    }
    const c = await api.post<GameCollection>(`/collections/${id}/games`, { game_ids: [...selected.value] })
    selected.value = new Set()
    collections.value = await api.get<GameCollection[]>('/collections')
    notice.value = `Added to ${c.name} (${c.games} games)`
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function runJob(what: 'scan' | 'verify' | 'cues') {
  running.value = what
  error.value = notice.value = null
  try {
    let job = await api.post<Job>(`/romsets/${romsetId.value}/${what}`, {})
    while (job.status === 'queued' || job.status === 'running') {
      await new Promise((r) => setTimeout(r, 1000))
      job = await api.get<Job>(`/jobs/${job.id}`)
    }
    if (job.status === 'failed') error.value = job.error
    else notice.value = job.message
    await reload()
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    running.value = null
  }
}

async function libraryChanged(message: string) {
  error.value = null
  notice.value = message
  await reload()
}

async function remove() {
  if (!romset.value) return
  if (!await ask(`Remove "${romset.value.name}" and its game list from romArr? Files on disk are not touched.`)) return
  try {
    await api.delete(`/romsets/${romsetId.value}`)
    router.push('/')
  } catch (e) {
    error.value = (e as Error).message
  }
}

watch(romsetId, () => {
  filter.value = 'all'
  query.value = ''
  offset.value = 0
  reload()
})
onMounted(async () => {
  await reload()
  collections.value = await api.get<GameCollection[]>('/collections').catch(() => [])
})
</script>

<template>
  <div class="mb-1 small"><RouterLink to="/">Overview</RouterLink> / {{ romset?.name ?? '…' }}</div>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>
  <div v-if="notice" class="alert alert-success py-2">{{ notice }}</div>

  <template v-if="romset">
    <div class="d-flex flex-wrap gap-2 align-items-center mb-2">
      <h1 class="h3 mb-0 me-auto">{{ romset.name }}</h1>
      <RouterLink :to="`/export?romset=${romset.id}`" class="btn btn-outline-primary btn-sm">Export</RouterLink>
      <button class="btn btn-outline-secondary btn-sm" type="button" :disabled="!!running" title="Adopt files put in the folder by hand, forget deleted ones" @click="runJob('scan')">
        {{ running === 'scan' ? 'Scanning…' : 'Scan folder' }}
      </button>
      <button class="btn btn-outline-secondary btn-sm" type="button" :disabled="!!running" title="Re-read every file and compare checksums (bitrot)" @click="runJob('verify')">
        {{ running === 'verify' ? 'Checking…' : 'Check files' }}
      </button>
      <button
        v-if="romset.source === 'Redump'"
        class="btn btn-outline-secondary btn-sm"
        type="button"
        :disabled="!!running"
        title="Download this system's cue sheets from redump.info (needs internet). Games that only miss their cue are completed; the rest wait for their bins."
        @click="runJob('cues')"
      >
        {{ running === 'cues' ? 'Getting cue sheets…' : 'Get cue sheets' }}
      </button>
      <button class="btn btn-outline-danger btn-sm" type="button" @click="remove">Remove romset</button>
    </div>
    <div class="small text-body-secondary mb-3">
      {{ romset.source }}<template v-if="romset.dat_version"> DAT {{ romset.dat_version }}</template>
      <template v-if="romset.dat_imported_at"> · imported {{ formatTime(romset.dat_imported_at) }}</template>
      · <span class="font-monospace">{{ romset.path }}</span>
    </div>
    <div class="d-flex flex-wrap gap-2 align-items-center mb-3 small">
      <label for="storage-format" class="text-body-secondary">Store games as</label>
      <select id="storage-format" class="form-select form-select-sm w-auto" :value="romset.storage_format" @change="setFormat">
        <option v-for="f in formats" :key="f.value" :value="f.value">{{ f.label }}</option>
      </select>
    </div>
    <div class="d-flex flex-wrap gap-2 align-items-center mb-3 small">
      <RomsetLibrary :romset="romset" @changed="libraryChanged" />
    </div>
    <RomsetMaintenance :romset-id="romset.id" :format="romset.storage_format" @changed="reload" />
    <RomsetProgress :counts="romset.counts" :height="10" />
    <div class="small text-body-secondary mt-1 mb-3">
      {{ romset.counts.owned.toLocaleString() }} of {{ romset.counts.wanted.toLocaleString() }} wanted games owned
      ({{ percent }}%) · {{ romset.counts.missing.toLocaleString() }} missing
      <template v-if="romset.counts.unwanted"> · {{ romset.counts.unwanted.toLocaleString() }} not wanted</template>
    </div>

    <div class="d-flex flex-wrap gap-2 mb-3">
      <label for="game-search" class="visually-hidden">Filter games</label>
      <input
        id="game-search"
        v-model="query"
        class="form-control"
        style="flex: 1 1 240px"
        placeholder="Filter by name…"
        @input="searchChanged"
      />
      <div class="btn-group flex-wrap" role="group" aria-label="Show">
        <button
          v-for="f in filters"
          :key="f.key"
          type="button"
          class="btn"
          :class="filter === f.key ? 'btn-secondary' : 'btn-outline-secondary'"
          :aria-pressed="filter === f.key"
          @click="setFilter(f.key)"
        >
          {{ f.label }}<span v-if="f.count != null" class="ms-1 opacity-75">{{ f.count.toLocaleString() }}</span>
        </button>
      </div>
    </div>

    <div v-if="page" class="d-flex flex-wrap gap-2 align-items-center mb-2 small">
      <span class="me-auto text-body-secondary">
        {{ page.total.toLocaleString() }} games<template v-if="selected.size"> · {{ selected.size }} selected</template>
      </span>
      <template v-if="selected.size">
        <button class="btn btn-sm btn-outline-secondary" type="button" :disabled="busy" @click="setWanted(true, 'selected')">Mark wanted</button>
        <button class="btn btn-sm btn-outline-secondary" type="button" :disabled="busy" @click="setWanted(false, 'selected')">Mark not wanted</button>
        <label for="add-to-collection" class="visually-hidden">Add selected games to a collection</label>
        <select id="add-to-collection" class="form-select form-select-sm w-auto" :disabled="busy" @change="addToCollection">
          <option value="">Add to collection…</option>
          <option v-for="c in manualCollections" :key="c.id" :value="c.id">{{ c.name }}</option>
          <option value="new">New collection…</option>
        </select>
      </template>
      <template v-else-if="query.trim() && page.total">
        <button class="btn btn-sm btn-outline-secondary" type="button" :disabled="busy" @click="setWanted(true, 'matching')">Mark all {{ page.total }} wanted</button>
        <button class="btn btn-sm btn-outline-secondary" type="button" :disabled="busy" @click="setWanted(false, 'matching')">Mark all {{ page.total }} not wanted</button>
      </template>
    </div>

    <div v-if="page" class="table-responsive">
      <table class="table table-hover align-middle">
        <thead>
          <tr>
            <th scope="col" style="width: 2.5rem">
              <input class="form-check-input" type="checkbox" :checked="allOnPageSelected" aria-label="Select all on this page" @change="toggleAll" />
            </th>
            <th scope="col">Title</th>
            <th scope="col" class="text-end">Size</th>
            <th scope="col">Status</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="g in page.items" :key="g.id">
            <td>
              <input class="form-check-input" type="checkbox" :checked="selected.has(g.id)" :aria-label="`Select ${g.name}`" @change="toggle(g.id)" />
            </td>
            <th scope="row" class="fw-medium">
              <RouterLink :to="`/games/${g.id}`">{{ g.name }}</RouterLink>
              <span v-if="g.rom_count > 1" class="small text-body-secondary fw-normal"> · {{ g.rom_count }} files</span>
            </th>
            <td class="text-end text-body-secondary text-nowrap">{{ formatBytes(g.size) }}</td>
            <td class="text-nowrap">
              <span v-if="g.dat_status === 'removed'" class="text-body-secondary">No longer in DAT</span>
              <span v-else-if="g.owned" class="text-success-emphasis fw-semibold">Owned</span>
              <span v-else-if="g.partial" class="text-info-emphasis fw-semibold">Partly owned</span>
              <span v-else-if="g.is_bios" class="text-body-secondary">BIOS</span>
              <span v-else-if="!g.countable" class="text-body-secondary">Not dumped</span>
              <span v-else-if="!g.wanted" class="text-body-secondary">Not wanted</span>
              <span v-else class="text-warning fw-semibold">Missing</span>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-if="!page.items.length" class="text-body-secondary">No games match.</p>
    </div>

    <nav v-if="page && page.total > PAGE_SIZE" class="d-flex gap-2 align-items-center" aria-label="Pages">
      <button class="btn btn-sm btn-outline-secondary" type="button" :disabled="offset === 0" @click="go(-1)">Previous</button>
      <span class="small text-body-secondary">
        {{ offset + 1 }}–{{ Math.min(offset + PAGE_SIZE, page.total) }} of {{ page.total.toLocaleString() }}
      </span>
      <button class="btn btn-sm btn-outline-secondary" type="button" :disabled="offset + PAGE_SIZE >= page.total" @click="go(1)">Next</button>
    </nav>
  </template>
</template>
