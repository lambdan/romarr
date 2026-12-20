<script setup lang="ts">
import { ask } from '../dialog'
import { computed, onMounted, ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { api, type CollectionRules, type GameCollection, type Romset } from '../api'
import { formatBytes } from '../format'
import type { CollectionGame } from '../api'

const route = useRoute()
const router = useRouter()
const id = computed(() => Number(route.params.id))
const collection = ref<GameCollection | null>(null)
const items = ref<CollectionGame[]>([])
const total = ref(0)
const romsets = ref<Romset[]>([])
const rules = ref<CollectionRules | null>(null)
const error = ref<string | null>(null)
const saved = ref(false)

async function load() {
  try {
    collection.value = await api.get<GameCollection>(`/collections/${id.value}`)
    const page = await api.get<{ total: number; items: CollectionGame[] }>(`/collections/${id.value}/games?limit=500`)
    items.value = page.items
    total.value = page.total
    rules.value = collection.value.rules ? { ...collection.value.rules } : null
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function saveRules() {
  if (!rules.value) return
  try {
    await api.patch(`/collections/${id.value}`, { rules: rules.value })
    saved.value = true
    window.setTimeout(() => (saved.value = false), 2000)
    await load()
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function removeGame(gameId: number) {
  await api.post(`/collections/${id.value}/games/remove`, { game_ids: [gameId] })
  await load()
}

async function remove() {
  if (!collection.value || !await ask(`Delete the collection "${collection.value.name}"? Games and files stay.`)) return
  await api.delete(`/collections/${id.value}`)
  router.push('/collections')
}

onMounted(async () => {
  await load()
  romsets.value = await api.get<Romset[]>('/romsets').catch(() => [])
})
</script>

<template>
  <div class="mb-1 small"><RouterLink to="/collections">Collections</RouterLink> / {{ collection?.name ?? '…' }}</div>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>
  <template v-if="collection">
    <div class="d-flex flex-wrap gap-2 align-items-center mb-2">
      <h1 class="h3 mb-0 me-auto">{{ collection.name }}</h1>
      <RouterLink :to="`/export?collection=${collection.id}`" class="btn btn-primary btn-sm">Export</RouterLink>
      <button class="btn btn-outline-danger btn-sm" type="button" @click="remove">Delete collection</button>
    </div>
    <p class="small text-body-secondary">
      {{ collection.owned.toLocaleString() }} of {{ collection.games.toLocaleString() }} games owned ·
      {{ collection.kind === 'rules' ? 'picked by rules' : 'hand-picked: add games from a romset page' }}
    </p>

    <section v-if="rules" class="card mb-4">
      <div class="card-body">
        <h2 class="h6">Rules</h2>
        <form class="row g-2 align-items-end" @submit.prevent="saveRules">
          <div class="col-12 col-md-4">
            <label for="r-query" class="form-label small">Name contains</label>
            <input id="r-query" v-model="rules.query" class="form-control form-control-sm" />
          </div>
          <div class="col-12 col-md-4">
            <label for="r-romsets" class="form-label small">Romsets (none: all)</label>
            <select id="r-romsets" v-model="rules.romset_ids" class="form-select form-select-sm" multiple size="3">
              <option v-for="r in romsets" :key="r.id" :value="r.id">{{ r.name }}</option>
            </select>
          </div>
          <div class="col-12 col-md-4">
            <label for="r-owned" class="form-label small">Show</label>
            <select id="r-owned" v-model="rules.owned" class="form-select form-select-sm">
              <option value="any">Owned and missing</option>
              <option value="owned">Only owned</option>
              <option value="missing">Only missing</option>
            </select>
          </div>
          <div class="col-12 d-flex flex-wrap gap-3">
            <div class="form-check">
              <input id="r-1g1r" v-model="rules.one_g1r" class="form-check-input" type="checkbox" />
              <label class="form-check-label small" for="r-1g1r">One game, one ROM</label>
            </div>
            <div class="form-check">
              <input id="r-unrel" v-model="rules.include_unreleased" class="form-check-input" type="checkbox" />
              <label class="form-check-label small" for="r-unrel">Include betas, protos and demos</label>
            </div>
            <div class="form-check">
              <input id="r-wanted" v-model="rules.wanted_only" class="form-check-input" type="checkbox" />
              <label class="form-check-label small" for="r-wanted">Only wanted games</label>
            </div>
            <button class="btn btn-sm btn-primary ms-auto" type="submit">Save rules</button>
            <span v-if="saved" class="small text-success-emphasis align-self-center">Saved</span>
          </div>
        </form>
      </div>
    </section>

    <div class="table-responsive">
      <table class="table table-hover align-middle">
        <thead>
          <tr>
            <th scope="col">Game</th>
            <th scope="col">Romset</th>
            <th scope="col" class="text-end">Size</th>
            <th scope="col">Status</th>
            <th v-if="collection.kind === 'manual'" scope="col"><span class="visually-hidden">Actions</span></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="g in items" :key="g.id">
            <th scope="row" class="fw-medium"><RouterLink :to="`/games/${g.id}`">{{ g.name }}</RouterLink></th>
            <td class="text-body-secondary small">{{ g.romset_name }}</td>
            <td class="text-end text-nowrap text-body-secondary">{{ formatBytes(g.size) }}</td>
            <td>
              <span v-if="g.owned" class="text-success-emphasis fw-semibold">Owned</span>
              <span v-else class="text-warning fw-semibold">Missing</span>
            </td>
            <td v-if="collection.kind === 'manual'" class="text-end">
              <button class="btn btn-sm btn-outline-secondary" type="button" :aria-label="`Remove ${g.name} from the collection`" @click="removeGame(g.id)">Remove</button>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-if="!items.length" class="text-body-secondary">No games.</p>
      <p v-else-if="total > items.length" class="small text-body-secondary">Showing {{ items.length }} of {{ total }}.</p>
    </div>
  </template>
</template>
