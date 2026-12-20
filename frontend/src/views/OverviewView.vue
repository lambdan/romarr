<script setup lang="ts">
import { ask } from '../dialog'
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { api, type Library, type Romset, type SystemStatus } from '../api'
import RomsetProgress from '../components/RomsetProgress.vue'
import { formatBytes } from '../format'
import { usePolling } from '../polling'

const romsets = ref<Romset[] | null>(null)
const libraries = ref<Library[] | null>(null)
const status = ref<SystemStatus | null>(null)
const error = ref<string | null>(null)

const totals = computed(() => {
  const list = romsets.value ?? []
  return {
    owned: list.reduce((n, r) => n + r.counts.owned, 0),
    wanted: list.reduce((n, r) => n + r.counts.wanted, 0),
  }
})
const missingTools = computed(
  () => status.value?.tools.filter((t) => !t.available && !t.optional).map((t) => t.name) ?? [],
)

usePolling(async () => {
  try {
    ;[romsets.value, libraries.value] = await Promise.all([
      api.get<Romset[]>('/romsets'),
      api.get<Library[]>('/libraries'),
    ])
    status.value ??= await api.get<SystemStatus>('/system/status')
    const ids = new Set(romsets.value.map((r) => r.id))
    if ([...selected.value].some((id) => !ids.has(id))) selected.value = new Set([...selected.value].filter((id) => ids.has(id)))
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
}, 10000)

function percent(r: Romset) {
  return r.counts.wanted ? Math.floor((r.counts.owned / r.counts.wanted) * 100) : 0
}

// Cards or a sortable list; both remembered in this browser.
type View = 'cards' | 'list'
type SortKey = 'name' | 'system' | 'source' | 'total' | 'wanted' | 'owned' | 'missing' | 'fill' | 'size' | 'library'
const view = ref<View>(localStorage.getItem('overview.view') === 'list' ? 'list' : 'cards')
const saved = JSON.parse(localStorage.getItem('overview.sort') ?? '{}') as {
  key?: SortKey
  desc?: boolean
}
const sortKey = ref<SortKey>(saved.key ?? 'name')
const sortDesc = ref(saved.desc ?? false)
const filter = ref('')
watch(view, (v) => localStorage.setItem('overview.view', v))
watch([sortKey, sortDesc], () =>
  localStorage.setItem('overview.sort', JSON.stringify({ key: sortKey.value, desc: sortDesc.value })),
)

const columns: { key: SortKey; label: string; numeric?: boolean; cls?: string }[] = [
  { key: 'name', label: 'Romset' },
  { key: 'system', label: 'System', cls: 'd-none d-xxl-table-cell' },
  { key: 'source', label: 'Source', cls: 'd-none d-md-table-cell' },
  { key: 'total', label: 'Games', numeric: true, cls: 'd-none d-lg-table-cell' },
  { key: 'wanted', label: 'Wanted', numeric: true, cls: 'd-none d-md-table-cell' },
  { key: 'owned', label: 'Owned', numeric: true },
  { key: 'missing', label: 'Missing', numeric: true, cls: 'd-none d-sm-table-cell' },
  { key: 'fill', label: 'Complete', numeric: true },
  { key: 'size', label: 'Size', numeric: true, cls: 'd-none d-sm-table-cell' },
  { key: 'library', label: 'Library', cls: 'd-none d-lg-table-cell' },
]

const colClass = (key: SortKey) => columns.find((c) => c.key === key)?.cls ?? ''

function sortValue(r: Romset, key: SortKey): string | number {
  switch (key) {
    case 'name':
      return r.name.toLowerCase()
    case 'system':
      return r.system.name.toLowerCase()
    case 'source':
      return r.source.toLowerCase()
    case 'library':
      return r.library.name.toLowerCase()
    case 'fill':
      return r.counts.wanted ? r.counts.owned / r.counts.wanted : -1
    case 'size':
      return r.size_on_disk
    default:
      return r.counts[key]
  }
}

function sortBy(key: SortKey) {
  if (sortKey.value === key) sortDesc.value = !sortDesc.value
  else {
    sortKey.value = key
    // Numbers read best biggest first; names A to Z.
    sortDesc.value = columns.find((c) => c.key === key)?.numeric ?? false
  }
}

// Selection (list view): delete several romsets at once.
const selected = ref(new Set<number>())
const deleting = ref(false)
const allShownSelected = computed(() => shown.value.length > 0 && shown.value.every((r) => selected.value.has(r.id)))
const someShownSelected = computed(() => shown.value.some((r) => selected.value.has(r.id)))

function toggle(id: number) {
  const next = new Set(selected.value)
  if (!next.delete(id)) next.add(id)
  selected.value = next
}

function toggleAllShown() {
  const next = new Set(selected.value)
  const all = allShownSelected.value
  for (const r of shown.value) {
    if (all) next.delete(r.id)
    else next.add(r.id)
  }
  selected.value = next
}

async function deleteSelected() {
  const chosen = (romsets.value ?? []).filter((r) => selected.value.has(r.id))
  if (!chosen.length) return
  const withFiles = chosen.filter((r) => r.size_on_disk > 0)
  const bytes = withFiles.reduce((n, r) => n + r.size_on_disk, 0)
  let text = `Remove ${chosen.length} romset${chosen.length === 1 ? '' : 's'} and their game lists from romArr?`
  if (withFiles.length)
    text += `\n\n${withFiles.length} of them have files on disk (${formatBytes(bytes)}). The files stay in their folders, untouched.`
  else text += '\n\nNone of them have files on disk.'
  if (!await ask(text)) return
  deleting.value = true
  error.value = null
  try {
    for (const r of chosen) {
      await api.delete(`/romsets/${r.id}`)
      const next = new Set(selected.value)
      next.delete(r.id)
      selected.value = next
      romsets.value = (romsets.value ?? []).filter((x) => x.id !== r.id)
    }
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    deleting.value = false
  }
}

const shown = computed(() => {
  const q = filter.value.trim().toLowerCase()
  const list = (romsets.value ?? []).filter(
    (r) => !q || r.name.toLowerCase().includes(q) || r.system.name.toLowerCase().includes(q),
  )
  if (view.value === 'cards') return list
  const dir = sortDesc.value ? -1 : 1
  return [...list].sort((a, b) => {
    const x = sortValue(a, sortKey.value)
    const y = sortValue(b, sortKey.value)
    return (x < y ? -1 : x > y ? 1 : 0) * dir || a.name.localeCompare(b.name)
  })
})
</script>

<template>
  <div class="d-flex flex-wrap gap-2 align-items-center mb-4">
    <h1 class="h3 mb-0 me-auto">Overview</h1>
    <RouterLink to="/romsets/add" class="btn btn-primary">+ Add romset</RouterLink>
  </div>

  <div v-if="error" class="alert alert-danger">Can't reach romArr: {{ error }}</div>
  <div v-if="libraries && libraries.length === 0" class="alert alert-info">
    No libraries yet.
    <RouterLink to="/settings">Add the folder your ROMs will be stored in</RouterLink>
    to get started.
  </div>
  <div v-if="missingTools.length" class="alert alert-warning">
    Not found: {{ missingTools.join(', ') }}.
    <RouterLink to="/system">Details</RouterLink>
  </div>

  <div class="row g-3 mb-4">
    <div class="col-6 col-lg-3">
      <div class="card h-100">
        <div class="card-body">
          <div class="stat-label">Romsets</div>
          <div class="stat-value">{{ romsets?.length ?? '—' }}</div>
        </div>
      </div>
    </div>
    <div class="col-6 col-lg-3">
      <div class="card h-100">
        <div class="card-body">
          <div class="stat-label">Wanted games owned</div>
          <div class="stat-value">
            {{ totals.owned.toLocaleString() }}
            <span class="fs-6 text-body-secondary fw-normal">/ {{ totals.wanted.toLocaleString() }}</span>
          </div>
        </div>
      </div>
    </div>
  </div>

  <p v-if="romsets && romsets.length === 0" class="text-body-secondary">
    No romsets yet. <RouterLink to="/romsets/add">Import a DAT</RouterLink> to add one.
  </p>

  <div v-if="romsets && romsets.length" class="d-flex flex-wrap gap-2 align-items-center mb-3">
    <input
      v-model="filter"
      type="search"
      class="form-control form-control-sm me-auto"
      style="max-width: 20rem"
      placeholder="Filter romsets…"
      aria-label="Filter romsets by name or system"
    />
    <template v-if="view === 'list' && selected.size">
      <span class="small text-body-secondary">{{ selected.size }} selected</span>
      <button type="button" class="btn btn-sm btn-outline-secondary" @click="selected = new Set()">Clear</button>
      <button type="button" class="btn btn-sm btn-outline-danger" :disabled="deleting" @click="deleteSelected">
        {{ deleting ? 'Deleting…' : 'Delete' }}
      </button>
    </template>
    <div class="btn-group btn-group-sm" role="group" aria-label="Layout">
      <button
        type="button"
        class="btn btn-outline-secondary"
        :class="{ active: view === 'cards' }"
        :aria-pressed="view === 'cards'"
        @click="view = 'cards'"
      >
        Cards
      </button>
      <button
        type="button"
        class="btn btn-outline-secondary"
        :class="{ active: view === 'list' }"
        :aria-pressed="view === 'list'"
        @click="view = 'list'"
      >
        List
      </button>
    </div>
  </div>
  <p v-if="romsets && romsets.length && !shown.length" class="text-body-secondary">No romsets match "{{ filter }}".</p>

  <div v-if="view === 'list' && shown.length" class="table-responsive">
    <table class="table table-hover align-middle romset-table">
      <thead>
        <tr>
          <th scope="col" class="select-cell">
            <input
              type="checkbox"
              class="form-check-input"
              :checked="allShownSelected"
              :indeterminate="someShownSelected && !allShownSelected"
              aria-label="Select all shown romsets"
              @change="toggleAllShown"
            />
          </th>
          <th
            v-for="c in columns"
            :key="c.key"
            scope="col"
            :class="[c.cls, { 'text-end': c.numeric }]"
            :aria-sort="sortKey === c.key ? (sortDesc ? 'descending' : 'ascending') : 'none'"
          >
            <button type="button" class="sort-btn" @click="sortBy(c.key)">
              {{ c.label
              }}<span class="sort-mark" aria-hidden="true">{{ sortKey === c.key ? (sortDesc ? '▼' : '▲') : '' }}</span>
            </button>
          </th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="r in shown" :key="r.id" :class="{ 'table-active': selected.has(r.id) }">
          <td class="select-cell">
            <input
              type="checkbox"
              class="form-check-input"
              :checked="selected.has(r.id)"
              :aria-label="`Select ${r.name}`"
              @change="toggle(r.id)"
            />
          </td>
          <td class="name-cell">
            <RouterLink :to="`/romsets/${r.id}`" class="fw-semibold text-decoration-none">{{ r.name }}</RouterLink>
          </td>
          <td class="text-body-secondary" :class="colClass('system')">{{ r.system.name }}</td>
          <td :class="colClass('source')">
            <span class="badge text-bg-dark border">{{ r.source }}</span>
          </td>
          <td class="text-end" :class="colClass('total')">{{ r.counts.total.toLocaleString() }}</td>
          <td class="text-end" :class="colClass('wanted')">{{ r.counts.wanted.toLocaleString() }}</td>
          <td class="text-end">{{ r.counts.owned.toLocaleString() }}</td>
          <td class="text-end" :class="colClass('missing')">{{ r.counts.missing.toLocaleString() }}</td>
          <td class="text-end">
            <div class="d-flex align-items-center gap-2 justify-content-end">
              <RomsetProgress :counts="r.counts" :height="6" class="fill-bar d-none d-sm-flex" />
              <span class="fill-pct">{{ percent(r) }}%</span>
            </div>
          </td>
          <td class="text-end text-nowrap" :class="colClass('size')">
            {{ r.size_on_disk ? formatBytes(r.size_on_disk) : '—' }}
          </td>
          <td class="text-body-secondary" :class="colClass('library')">{{ r.library.name }}</td>
        </tr>
      </tbody>
    </table>
  </div>

  <div v-else class="row g-3">
    <div v-for="r in shown" :key="r.id" class="col-12 col-md-6 col-xl-4">
      <RouterLink :to="`/romsets/${r.id}`" class="card h-100 text-decoration-none text-body romset-card">
        <div class="card-body d-flex flex-column gap-2">
          <div class="d-flex justify-content-between gap-2 align-items-start">
            <span class="fw-semibold">{{ r.name }}</span>
            <span class="badge text-bg-dark border flex-shrink-0">{{ r.source }}</span>
          </div>
          <RomsetProgress :counts="r.counts" />
          <div class="d-flex justify-content-between small text-body-secondary">
            <span
              >{{ r.counts.owned.toLocaleString() }} / {{ r.counts.wanted.toLocaleString() }} · {{ percent(r) }}%</span
            >
            <span>{{ r.library.name }}</span>
          </div>
        </div>
      </RouterLink>
    </div>
  </div>
</template>

<style scoped>
.romset-card:hover {
  border-color: #5aa9ff;
}
.select-cell {
  width: 1px;
}
.romset-table th {
  white-space: nowrap;
}
.sort-btn {
  background: none;
  border: 0;
  padding: 0;
  color: inherit;
  font: inherit;
  font-weight: 600;
}
.sort-mark {
  display: inline-block;
  width: 1em;
  font-size: 0.7em;
  margin-left: 0.2em;
}
@media (min-width: 768px) {
  .name-cell {
    min-width: 12rem;
  }
}
.fill-bar {
  width: 5rem;
}
.fill-pct {
  min-width: 2.6em;
  font-variant-numeric: tabular-nums;
}
.romset-table td.text-end {
  font-variant-numeric: tabular-nums;
}
</style>
