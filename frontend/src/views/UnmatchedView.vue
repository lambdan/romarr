<script setup lang="ts">
import { ask } from '../dialog'
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { api, type Romset, type UnmatchedItem, type UnmatchedPage, type UnmatchedSummary } from '../api'
import { formatBytes, formatTime } from '../format'

type BulkAction = 'ignore' | 'restore' | 'forget' | 'delete'

const PAGE_SIZE = 50
const SOURCES: Record<string, string> = {
  bulk_scan: 'Bulk scan',
  import_folder: 'Import folder',
  upload: 'Upload',
  library_scan: 'Library scan',
}

const status = ref<'pending' | 'ignored'>('pending')
const q = ref('')
const source = ref('')
const ext = ref<string | null>(null)
const folder = ref<string | null>(null)
const offset = ref(0)
const page = ref<UnmatchedPage | null>(null)
const summary = ref<UnmatchedSummary | null>(null)
const selected = ref<Set<number>>(new Set())
const romsets = ref<Romset[]>([])
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const assigning = ref<number | null>(null)
const assign = ref({ romset_id: null as number | null, name: '' })

const customRomsets = computed(() => romsets.value.filter((r) => r.kind === 'custom'))
const filter = computed(() => ({
  status: status.value,
  ...(q.value.trim() && { q: q.value.trim() }),
  ...(source.value && { source: source.value }),
  ...(ext.value !== null && { ext: ext.value }),
  ...(folder.value !== null && { folder: folder.value }),
}))
// The folder all listed folders share, so the list can show just what differs.
const commonFolder = computed(() => {
  const keys = (summary.value?.folders ?? []).map((f) => f.key).filter((k) => k.startsWith('/'))
  if (keys.length < 2) return ''
  let parts = keys[0].split('/')
  for (const k of keys.slice(1)) {
    const other = k.split('/')
    let i = 0
    while (i < parts.length && parts[i] === other[i]) i++
    parts = parts.slice(0, i)
  }
  return parts.join('/')
})
const allOnPageSelected = computed(
  () => !!page.value?.items.length && page.value.items.every((i) => selected.value.has(i.id)),
)

function query(extra: Record<string, string> = {}, withFolder = true) {
  const { folder: _folder, ...rest } = filter.value as Record<string, string>
  return new URLSearchParams({ ...(withFolder ? filter.value : rest), ...extra }).toString()
}

async function load() {
  try {
    const [p, s] = await Promise.all([
      api.get<UnmatchedPage>(`/unmatched?${query({ limit: String(PAGE_SIZE), offset: String(offset.value) })}`),
      // The folder list ignores the chosen folder, so the others stay visible.
      api.get<UnmatchedSummary>(`/unmatched/summary?${query({}, false)}`),
    ])
    summary.value = s
    if (folder.value !== null && !s.folders.some((f) => f.key === folder.value)) {
      folder.value = null // emptied (eg everything in it was ignored): back to all folders
      offset.value = 0
      return load()
    }
    page.value = p
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
}

function refilter() {
  offset.value = 0
  selected.value = new Set()
  load()
}

function show(s: 'pending' | 'ignored') {
  status.value = s
  refilter()
}

function pickFolder(f: string | null) {
  folder.value = f
  refilter()
}

function go(delta: number) {
  offset.value = Math.max(0, offset.value + delta * PAGE_SIZE)
  load()
}

function toggle(id: number) {
  const next = new Set(selected.value)
  if (!next.delete(id)) next.add(id)
  selected.value = next
}

function togglePage() {
  const next = new Set(selected.value)
  const all = allOnPageSelected.value
  for (const i of page.value?.items ?? []) {
    if (all) next.delete(i.id)
    else next.add(i.id)
  }
  selected.value = next
}

function folderLabel(key: string) {
  if (!key) return '(unknown)'
  const prefix = commonFolder.value
  return prefix && key.startsWith(prefix + '/') ? key.slice(prefix.length + 1) : key
}

function sourceLabel(s: string) {
  return SOURCES[s] ?? s
}

function stem(name: string) {
  const i = name.lastIndexOf('.')
  return i > 0 ? name.slice(0, i) : name
}

function openAssign(item: UnmatchedItem) {
  assigning.value = item.id
  assign.value = { romset_id: customRomsets.value[0]?.id ?? null, name: stem(item.name) }
}

async function doAssign(item: UnmatchedItem) {
  try {
    await api.post(`/unmatched/${item.id}/assign`, assign.value)
    notice.value = `Importing ${item.name} as "${assign.value.name}"…`
    assigning.value = null
    window.setTimeout(load, 1500)
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function bulk(action: BulkAction) {
  const ids = selected.value.size ? [...selected.value] : null
  const count = ids ? ids.length : (page.value?.total ?? 0)
  const what = ids ? `${count.toLocaleString()} selected file(s)` : `all ${count.toLocaleString()} file(s) shown`
  if (
    action === 'delete' &&
    !await ask(`Delete ${what} from disk? Files found in your own folders are deleted there too.`)
  )
    return
  if (action === 'forget' && !ids && !await ask(`Forget ${what}? The files stay where they are.`)) return
  try {
    const r = await api.post<{ count: number }>(
      '/unmatched/bulk',
      ids ? { action, ids } : { action, filter: filter.value },
    )
    const done = { ignore: 'Ignored', restore: 'Un-ignored', forget: 'Forgot', delete: 'Deleted' }[action]
    notice.value = `${done} ${r.count.toLocaleString()} file(s).`
    selected.value = new Set()
    await load()
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function act(item: UnmatchedItem, action: 'ignore' | 'restore' | 'delete') {
  if (action === 'delete' && !await ask(`Delete ${item.name} from disk?`)) return
  try {
    if (action === 'delete') await api.delete(`/unmatched/${item.id}`)
    else await api.post(`/unmatched/${item.id}/${action}`, {})
    await load()
  } catch (e) {
    error.value = (e as Error).message
  }
}

let searchTimer: number | undefined
function onSearch() {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(refilter, 300)
}

onMounted(async () => {
  await load()
  romsets.value = await api.get<Romset[]>('/romsets').catch(() => [])
})
</script>

<template>
  <h1 class="h3 mb-2">Unmatched</h1>
  <p class="text-body-secondary small mb-3">
    Files whose checksum matches no game in any romset. They're checked again whenever you import a DAT. Add a hack,
    translation or homebrew to a custom romset, or ignore, forget or delete what you don't need. Text files, images and
    checksum files are never listed.
  </p>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>
  <div v-if="notice" class="alert alert-info alert-dismissible">
    {{ notice }}
    <button type="button" class="btn-close" aria-label="Close" @click="notice = null"></button>
  </div>

  <div class="d-flex flex-wrap gap-2 mb-3">
    <div class="btn-group" role="group" aria-label="Show">
      <button
        type="button"
        class="btn"
        :class="status === 'pending' ? 'btn-secondary' : 'btn-outline-secondary'"
        :aria-pressed="status === 'pending'"
        @click="show('pending')"
      >
        Waiting
      </button>
      <button
        type="button"
        class="btn"
        :class="status === 'ignored' ? 'btn-secondary' : 'btn-outline-secondary'"
        :aria-pressed="status === 'ignored'"
        @click="show('ignored')"
      >
        Ignored
      </button>
    </div>
    <input
      v-model="q"
      type="search"
      class="form-control w-auto flex-grow-1"
      placeholder="Search name or folder"
      aria-label="Search"
      @input="onSearch"
    />
    <select v-model="source" class="form-select w-auto" aria-label="Source" @change="refilter">
      <option value="">All sources</option>
      <option v-for="s in summary?.sources ?? []" :key="s.key" :value="s.key">
        {{ sourceLabel(s.key) }} ({{ s.count.toLocaleString() }})
      </option>
    </select>
    <select v-model="ext" class="form-select w-auto" aria-label="File type" @change="refilter">
      <option :value="null">All file types</option>
      <option v-for="e in summary?.extensions ?? []" :key="e.key" :value="e.key">
        {{ e.key || '(none)' }} ({{ e.count.toLocaleString() }})
      </option>
    </select>
  </div>

  <div class="row g-3">
    <div class="col-lg-4">
      <h2 class="h6">Folders</h2>
      <p v-if="commonFolder" class="small text-body-secondary font-monospace text-break mb-1">in {{ commonFolder }}/</p>
      <div class="list-group small">
        <button
          type="button"
          class="list-group-item list-group-item-action d-flex justify-content-between"
          :class="{ active: folder === null }"
          @click="pickFolder(null)"
        >
          <span>All folders</span>
          <span>{{ summary?.total.toLocaleString() }}</span>
        </button>
        <button
          v-for="f in summary?.folders ?? []"
          :key="f.key"
          type="button"
          class="list-group-item list-group-item-action d-flex justify-content-between gap-2"
          :class="{ active: folder === f.key }"
          :title="f.key"
          @click="pickFolder(f.key)"
        >
          <span class="font-monospace text-break">{{ folderLabel(f.key) }}</span>
          <span class="text-nowrap">{{ f.count.toLocaleString() }} · {{ formatBytes(f.size) }}</span>
        </button>
      </div>
    </div>

    <div class="col-lg-8">
      <div v-if="page && page.total" class="d-flex flex-wrap gap-2 align-items-center mb-2">
        <div class="form-check mb-0 me-2">
          <input
            id="select-page"
            class="form-check-input"
            type="checkbox"
            :checked="allOnPageSelected"
            @change="togglePage"
          />
          <label class="form-check-label small" for="select-page">Select page</label>
        </div>
        <span class="small text-body-secondary me-auto">
          {{
            selected.size ? `${selected.size.toLocaleString()} selected` : `All ${page.total.toLocaleString()} shown`
          }}
        </span>
        <button
          v-if="status === 'pending'"
          class="btn btn-sm btn-outline-secondary"
          type="button"
          @click="bulk('ignore')"
        >
          Ignore
        </button>
        <button v-else class="btn btn-sm btn-outline-secondary" type="button" @click="bulk('restore')">
          Un-ignore
        </button>
        <button
          class="btn btn-sm btn-outline-secondary"
          type="button"
          title="Remove from this list; the files stay where they are"
          @click="bulk('forget')"
        >
          Forget
        </button>
        <button class="btn btn-sm btn-outline-danger" type="button" @click="bulk('delete')">Delete</button>
      </div>

      <p v-if="page && !page.items.length" class="text-body-secondary">Nothing here.</p>

      <div v-for="item in page?.items ?? []" :key="item.id" class="card mb-2">
        <div class="card-body py-2">
          <div class="d-flex flex-wrap gap-2 align-items-start">
            <div class="d-flex gap-2 me-auto text-break">
              <input
                class="form-check-input mt-1 flex-shrink-0"
                type="checkbox"
                :checked="selected.has(item.id)"
                :aria-label="`Select ${item.name}`"
                @change="toggle(item.id)"
              />
              <div>
                <div class="fw-semibold">{{ item.name }}</div>
                <div class="small text-body-secondary">
                  {{ formatBytes(item.size) }} · CRC32 <span class="font-monospace">{{ item.crc32 }}</span> ·
                  {{ sourceLabel(item.source) }} · {{ formatTime(item.created_at) }}
                </div>
                <div class="small text-body-secondary font-monospace text-break">{{ item.found_in ?? item.path }}</div>
                <div v-if="item.suggestions.length" class="small mt-1">
                  Looks like:
                  <span v-for="(s, i) in item.suggestions" :key="s.game_id">
                    <RouterLink :to="`/games/${s.game_id}`">{{ s.game_name }}</RouterLink>
                    <span class="text-body-secondary"> ({{ s.romset_name }})</span
                    >{{ i < item.suggestions.length - 1 ? ', ' : '' }}
                  </span>
                </div>
              </div>
            </div>
            <div class="d-flex gap-1 flex-shrink-0">
              <button
                v-if="item.status === 'pending'"
                class="btn btn-sm btn-outline-primary"
                type="button"
                @click="openAssign(item)"
              >
                Add to romset
              </button>
              <button
                v-if="item.status === 'pending'"
                class="btn btn-sm btn-outline-secondary"
                type="button"
                @click="act(item, 'ignore')"
              >
                Ignore
              </button>
              <button v-else class="btn btn-sm btn-outline-secondary" type="button" @click="act(item, 'restore')">
                Un-ignore
              </button>
              <button class="btn btn-sm btn-outline-danger" type="button" @click="act(item, 'delete')">Delete</button>
            </div>
          </div>

          <form v-if="assigning === item.id" class="row g-2 align-items-end mt-1" @submit.prevent="doAssign(item)">
            <template v-if="customRomsets.length">
              <div class="col-12 col-md-4">
                <label :for="`romset-${item.id}`" class="form-label small">Custom romset</label>
                <select
                  :id="`romset-${item.id}`"
                  v-model="assign.romset_id"
                  class="form-select form-select-sm"
                  required
                >
                  <option v-for="r in customRomsets" :key="r.id" :value="r.id">{{ r.name }}</option>
                </select>
              </div>
              <div class="col-12 col-md">
                <label :for="`name-${item.id}`" class="form-label small">Game name</label>
                <input :id="`name-${item.id}`" v-model="assign.name" class="form-control form-control-sm" required />
              </div>
              <div class="col-auto">
                <button class="btn btn-sm btn-primary" type="submit">Add</button>
                <button class="btn btn-sm btn-link" type="button" @click="assigning = null">Cancel</button>
              </div>
            </template>
            <p v-else class="small mb-0">
              No custom romsets yet. <RouterLink to="/romsets/add">Create one</RouterLink> (eg "GBA Hacks &amp;
              Translations") first.
            </p>
          </form>
        </div>
      </div>

      <nav v-if="page && page.total > PAGE_SIZE" class="d-flex gap-2 align-items-center" aria-label="Pages">
        <button class="btn btn-sm btn-outline-secondary" type="button" :disabled="offset === 0" @click="go(-1)">
          Previous
        </button>
        <span class="small text-body-secondary">
          {{ offset + 1 }}–{{ Math.min(offset + PAGE_SIZE, page.total) }} of {{ page.total.toLocaleString() }}
        </span>
        <button
          class="btn btn-sm btn-outline-secondary"
          type="button"
          :disabled="offset + PAGE_SIZE >= page.total"
          @click="go(1)"
        >
          Next
        </button>
      </nav>
    </div>
  </div>
</template>
