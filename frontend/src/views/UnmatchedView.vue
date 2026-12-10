<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { api, type Romset, type UnmatchedItem, type UnmatchedPage } from '../api'
import { formatBytes, formatTime } from '../format'

const status = ref<'pending' | 'ignored'>('pending')
const page = ref<UnmatchedPage | null>(null)
const romsets = ref<Romset[]>([])
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const assigning = ref<number | null>(null)
const assign = ref({ romset_id: null as number | null, name: '' })

const customRomsets = computed(() => romsets.value.filter((r) => r.kind === 'custom'))

async function load() {
  try {
    page.value = await api.get<UnmatchedPage>(`/unmatched?status=${status.value}`)
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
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

async function act(item: UnmatchedItem, action: 'ignore' | 'restore' | 'delete') {
  if (action === 'delete' && !confirm(`Delete ${item.name} from disk?`)) return
  try {
    if (action === 'delete') await api.delete(`/unmatched/${item.id}`)
    else await api.post(`/unmatched/${item.id}/${action}`, {})
    await load()
  } catch (e) {
    error.value = (e as Error).message
  }
}

function show(s: 'pending' | 'ignored') {
  status.value = s
  load()
}

onMounted(async () => {
  await load()
  romsets.value = await api.get<Romset[]>('/romsets').catch(() => [])
})
</script>

<template>
  <h1 class="h3 mb-2">Unmatched</h1>
  <p class="text-body-secondary small mb-3">
    Files whose checksum matches no game in any romset. They're checked again whenever you import a DAT.
    Add a hack, translation or homebrew to a custom romset, or ignore or delete what you don't need.
  </p>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>
  <div v-if="notice" class="alert alert-info">{{ notice }}</div>

  <div class="btn-group mb-3" role="group" aria-label="Show">
    <button type="button" class="btn" :class="status === 'pending' ? 'btn-secondary' : 'btn-outline-secondary'" :aria-pressed="status === 'pending'" @click="show('pending')">Waiting</button>
    <button type="button" class="btn" :class="status === 'ignored' ? 'btn-secondary' : 'btn-outline-secondary'" :aria-pressed="status === 'ignored'" @click="show('ignored')">Ignored</button>
  </div>

  <p v-if="page && !page.items.length" class="text-body-secondary">Nothing here.</p>

  <div v-for="item in page?.items ?? []" :key="item.id" class="card mb-2">
    <div class="card-body py-2">
      <div class="d-flex flex-wrap gap-2 align-items-start">
        <div class="me-auto text-break">
          <div class="fw-semibold">{{ item.name }}</div>
          <div class="small text-body-secondary">
            {{ formatBytes(item.size) }} · CRC32 <span class="font-monospace">{{ item.crc32 }}</span> ·
            {{ formatTime(item.created_at) }}
          </div>
          <div class="small text-body-secondary font-monospace text-break">{{ item.found_in ?? item.path }}</div>
          <div v-if="item.suggestions.length" class="small mt-1">
            Looks like:
            <span v-for="(s, i) in item.suggestions" :key="s.game_id">
              <RouterLink :to="`/games/${s.game_id}`">{{ s.game_name }}</RouterLink>
              <span class="text-body-secondary"> ({{ s.romset_name }})</span>{{ i < item.suggestions.length - 1 ? ', ' : '' }}
            </span>
          </div>
        </div>
        <div class="d-flex gap-1 flex-shrink-0">
          <button v-if="item.status === 'pending'" class="btn btn-sm btn-outline-primary" type="button" @click="openAssign(item)">Add to romset</button>
          <button v-if="item.status === 'pending'" class="btn btn-sm btn-outline-secondary" type="button" @click="act(item, 'ignore')">Ignore</button>
          <button v-else class="btn btn-sm btn-outline-secondary" type="button" @click="act(item, 'restore')">Un-ignore</button>
          <button class="btn btn-sm btn-outline-danger" type="button" @click="act(item, 'delete')">Delete</button>
        </div>
      </div>

      <form v-if="assigning === item.id" class="row g-2 align-items-end mt-1" @submit.prevent="doAssign(item)">
        <template v-if="customRomsets.length">
          <div class="col-12 col-md-4">
            <label :for="`romset-${item.id}`" class="form-label small">Custom romset</label>
            <select :id="`romset-${item.id}`" v-model="assign.romset_id" class="form-select form-select-sm" required>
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
          No custom romsets yet. <RouterLink to="/romsets/add">Create one</RouterLink> (eg "GBA Hacks &amp; Translations") first.
        </p>
      </form>
    </div>
  </div>
</template>
