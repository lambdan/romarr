<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { api, type GameDetail } from '../api'
import { formatBytes } from '../format'

const route = useRoute()
const gameId = computed(() => Number(route.params.id))
const game = ref<GameDetail | null>(null)
const error = ref<string | null>(null)

async function load() {
  try {
    game.value = await api.get<GameDetail>(`/games/${gameId.value}`)
    error.value = null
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

watch(gameId, load)
onMounted(load)
</script>

<template>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>
  <template v-if="game">
    <div class="mb-1 small">
      <RouterLink :to="`/romsets/${game.romset.id}`">{{ game.romset.name }}</RouterLink> / {{ game.name }}
    </div>
    <h1 class="h3 mb-3">{{ game.name }}</h1>

    <div class="d-flex flex-wrap gap-2 mb-3">
      <span v-if="game.owned" class="badge text-bg-success">Owned</span>
      <span v-else-if="game.countable && game.wanted && game.dat_status === 'present'" class="badge text-bg-warning">Missing</span>
      <span v-if="game.dat_status === 'removed'" class="badge text-bg-secondary">No longer in DAT</span>
      <span v-if="game.is_bios" class="badge text-bg-secondary">BIOS</span>
      <span v-if="!game.countable && !game.is_bios" class="badge text-bg-secondary">Not dumped yet</span>
      <span class="badge text-bg-dark border">{{ game.system.name }}</span>
      <span v-if="game.category" class="badge text-bg-dark border">{{ game.category }}</span>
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
              <span v-else-if="r.status === 'baddump'" class="text-warning">Known bad dump</span>
              <span v-else class="text-body-secondary">—</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>
</template>
