<script setup lang="ts">
import { ask } from '../dialog'
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { api, type Job, type PatchGameRef, type RomPatch, type Romset, type SearchResult } from '../api'
import { debounce } from '../debounce'

const props = defineProps<{ patch: RomPatch; customRomsets: Romset[] }>()
const emit = defineEmits<{ changed: [] }>()

const base = ref<PatchGameRef | null>(props.patch.suggested.find((g) => g.owned) ?? props.patch.suggested[0] ?? null)
const query = ref('')
const hits = ref<PatchGameRef[]>([])
const romsetId = ref<number | null>(props.customRomsets[0]?.id ?? null)
const name = ref('')
const busy = ref(false)
const error = ref<string | null>(null)

const stem = computed(() => props.patch.name.replace(/\.[^.]+$/, ''))
const defaultName = computed(() => (base.value ? `${base.value.name} [${stem.value}]` : ''))

const search = debounce(async () => {
  const q = query.value.trim()
  if (q.length < 2) {
    hits.value = []
    return
  }
  const res = await api.get<SearchResult>(`/search?q=${encodeURIComponent(q)}`)
  hits.value = res.items.slice(0, 8).map((h) => ({ id: h.id, name: h.name, romset_name: h.romset_name, owned: h.owned }))
}, 250)

function pick(g: PatchGameRef) {
  base.value = g
  hits.value = []
  query.value = ''
}

async function applyPatch() {
  if (!base.value || romsetId.value === null) return
  busy.value = true
  error.value = null
  try {
    let job = await api.post<Job>(`/patches/${props.patch.id}/apply`, {
      base_game_id: base.value.id,
      romset_id: romsetId.value,
      name: name.value.trim() || null,
    })
    while (job.status === 'queued' || job.status === 'running') {
      await new Promise((r) => setTimeout(r, 1000))
      job = await api.get<Job>(`/jobs/${job.id}`)
    }
    if (job.status === 'failed') error.value = job.error
    else emit('changed')
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}

async function remove() {
  if (!await ask(`Delete the patch ${props.patch.name}? A game made with it stays.`)) return
  await api.delete(`/patches/${props.patch.id}`)
  emit('changed')
}
</script>

<template>
  <section class="card mb-3">
    <div class="card-body">
      <div class="d-flex flex-wrap gap-2 align-items-baseline mb-2">
        <h2 class="h6 mb-0 me-auto text-break">{{ patch.name }}</h2>
        <span class="badge text-bg-dark border text-uppercase">{{ patch.format }}</span>
        <button class="btn btn-sm btn-outline-danger" type="button" :aria-label="`Delete ${patch.name}`" @click="remove">Delete</button>
      </div>

      <p v-if="patch.result_game" class="small mb-0">
        Applied:
        <RouterLink :to="`/games/${patch.result_game.id}`">{{ patch.result_game.name }}</RouterLink>
        in {{ patch.result_game.romset_name }}<template v-if="patch.base_game">, made from
          <RouterLink :to="`/games/${patch.base_game.id}`">{{ patch.base_game.name }}</RouterLink></template>.
      </p>

      <form v-else class="row g-2 align-items-end" @submit.prevent="applyPatch">
        <div v-if="error" class="col-12"><div class="alert alert-danger py-2 small mb-0">{{ error }}</div></div>
        <div class="col-12 col-lg-5 position-relative">
          <label :for="`base-${patch.id}`" class="form-label small">Game to patch</label>
          <div v-if="base" class="small mb-1">
            <strong>{{ base.name }}</strong> <span class="text-body-secondary">({{ base.romset_name }})</span>
            <span v-if="!base.owned" class="text-warning"> · not in the library yet</span>
          </div>
          <div v-else-if="patch.source_crc32" class="small text-warning mb-1">
            No game in your romsets has CRC32 {{ patch.source_crc32 }}, the file this patch is for.
          </div>
          <input :id="`base-${patch.id}`" v-model="query" class="form-control form-control-sm" placeholder="Search for another game…" autocomplete="off" @input="search" />
          <ul v-if="hits.length" class="list-group position-absolute w-100 shadow" style="z-index: 10">
            <li v-for="h in hits" :key="h.id" class="list-group-item list-group-item-action small" role="button" tabindex="0" @click="pick(h)" @keydown.enter.prevent="pick(h)">
              {{ h.name }} <span class="text-body-secondary">· {{ h.romset_name }}</span>
            </li>
          </ul>
        </div>
        <div class="col-12 col-md-6 col-lg-3">
          <label :for="`romset-${patch.id}`" class="form-label small">Add the result to</label>
          <select :id="`romset-${patch.id}`" v-model="romsetId" class="form-select form-select-sm" required>
            <option v-for="r in customRomsets" :key="r.id" :value="r.id">{{ r.name }}</option>
          </select>
        </div>
        <div class="col-12 col-md-6 col-lg-4">
          <label :for="`name-${patch.id}`" class="form-label small">Name</label>
          <input :id="`name-${patch.id}`" v-model="name" class="form-control form-control-sm" :placeholder="defaultName" />
        </div>
        <div class="col-12">
          <button class="btn btn-sm btn-primary" type="submit" :disabled="busy || !base || !base.owned || romsetId === null">
            {{ busy ? 'Applying…' : 'Apply patch' }}
          </button>
        </div>
      </form>
    </div>
  </section>
</template>
