<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { api, type GameCollection, type Romset } from '../api'

const router = useRouter()
const collections = ref<GameCollection[] | null>(null)
const romsets = ref<Romset[]>([])
const error = ref<string | null>(null)
const form = ref({ name: '', kind: 'manual' as 'manual' | 'rules', romset_ids: [] as number[], query: '', one_g1r: true })

async function load() {
  try {
    ;[collections.value, romsets.value] = await Promise.all([
      api.get<GameCollection[]>('/collections'),
      api.get<Romset[]>('/romsets'),
    ])
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function create() {
  error.value = null
  try {
    const body =
      form.value.kind === 'rules'
        ? {
            name: form.value.name,
            kind: 'rules',
            rules: { romset_ids: form.value.romset_ids, query: form.value.query || null, one_g1r: form.value.one_g1r },
          }
        : { name: form.value.name, kind: 'manual' }
    const c = await api.post<GameCollection>('/collections', body)
    router.push(`/collections/${c.id}`)
  } catch (e) {
    error.value = (e as Error).message
  }
}

onMounted(load)
</script>

<template>
  <h1 class="h3 mb-2">Collections</h1>
  <p class="text-body-secondary small mb-4">
    Your own selections of games from any romsets, eg "every Final Fantasy" or "Pocket favourites". A collection
    owns no files: it's a list you can browse and export. Hand-pick games (select them in a romset), or let rules
    pick them, including one game, one ROM (1G1R).
  </p>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>

  <div v-if="collections && collections.length" class="list-group mb-4">
    <RouterLink
      v-for="c in collections"
      :key="c.id"
      :to="`/collections/${c.id}`"
      class="list-group-item list-group-item-action d-flex gap-2 align-items-center"
    >
      <span class="me-auto fw-semibold">{{ c.name }}</span>
      <span class="small text-body-secondary">{{ c.kind === 'rules' ? 'Rules' : 'Hand-picked' }}</span>
      <span class="small">{{ c.owned.toLocaleString() }} / {{ c.games.toLocaleString() }} owned</span>
    </RouterLink>
  </div>
  <p v-else-if="collections" class="text-body-secondary">No collections yet.</p>

  <section class="card">
    <div class="card-body">
      <h2 class="h5">New collection</h2>
      <form class="row g-2 align-items-end" @submit.prevent="create">
        <div class="col-12 col-md-4">
          <label for="c-name" class="form-label small">Name</label>
          <input id="c-name" v-model="form.name" class="form-control" required placeholder="Pocket favourites" />
        </div>
        <div class="col-12 col-md-3">
          <label for="c-kind" class="form-label small">Games</label>
          <select id="c-kind" v-model="form.kind" class="form-select">
            <option value="manual">Hand-picked</option>
            <option value="rules">Picked by rules</option>
          </select>
        </div>
        <template v-if="form.kind === 'rules'">
          <div class="col-12 col-md-5">
            <label for="c-query" class="form-label small">Name contains (optional)</label>
            <input id="c-query" v-model="form.query" class="form-control" placeholder="final fantasy" />
          </div>
          <div class="col-12 col-md-6">
            <label for="c-romsets" class="form-label small">Romsets (none selected: all)</label>
            <select id="c-romsets" v-model="form.romset_ids" class="form-select" multiple size="4">
              <option v-for="r in romsets" :key="r.id" :value="r.id">{{ r.name }}</option>
            </select>
          </div>
          <div class="col-12 col-md-4">
            <div class="form-check">
              <input id="c-1g1r" v-model="form.one_g1r" class="form-check-input" type="checkbox" />
              <label class="form-check-label" for="c-1g1r">One game, one ROM (best region/revision)</label>
            </div>
          </div>
        </template>
        <div class="col-12 col-md-auto ms-md-auto">
          <button class="btn btn-primary w-100" type="submit">Create</button>
        </div>
      </form>
    </div>
  </section>
</template>
