<script setup lang="ts">
import { ref } from 'vue'
import { RouterLink } from 'vue-router'
import { api } from '../api'
import { formatBytes } from '../format'
import { usePolling } from '../polling'

interface Stats {
  totals: { romsets: number; games_owned: number; games_wanted: number; unmatched: number }
  counters: { key: string; label: string; value: number }[]
  libraries: {
    id: number
    name: string
    path: string
    files: number
    bytes: number
    disk_bytes: number
    free_bytes: number | null
    total_bytes: number | null
  }[]
  romsets: { id: number; name: string; library: string; files: number; bytes: number; owned: number; wanted: number }[]
}

const stats = ref<Stats | null>(null)
const error = ref<string | null>(null)
const BYTES = new Set(['bytes_read', 'bytes_saved_compression', 'bytes_saved_hardlinks', 'bytes_cleaned'])

function show(key: string, value: number) {
  return BYTES.has(key) ? formatBytes(value) : value.toLocaleString()
}

usePolling(async () => {
  try {
    stats.value = await api.get<Stats>('/stats')
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
}, 15000)
</script>

<template>
  <h1 class="h3 mb-4">Stats</h1>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>
  <template v-if="stats">
    <h2 class="h5">Storage</h2>
    <div class="table-responsive mb-4">
      <table class="table align-middle">
        <thead>
          <tr>
            <th scope="col">Library</th>
            <th scope="col" class="text-end">Files</th>
            <th scope="col" class="text-end">Size</th>
            <th scope="col" class="text-end">On disk</th>
            <th scope="col" class="text-end">Free</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="l in stats.libraries" :key="l.id">
            <th scope="row" class="fw-medium">{{ l.name }} <div class="small text-body-secondary font-monospace fw-normal">{{ l.path }}</div></th>
            <td class="text-end">{{ l.files.toLocaleString() }}</td>
            <td class="text-end">{{ formatBytes(l.bytes) }}</td>
            <td class="text-end">
              {{ formatBytes(l.disk_bytes) }}
              <div v-if="l.bytes > l.disk_bytes" class="small text-body-secondary">hardlinks save {{ formatBytes(l.bytes - l.disk_bytes) }}</div>
            </td>
            <td class="text-end">
              {{ formatBytes(l.free_bytes) }}
              <div v-if="l.total_bytes" class="small text-body-secondary">of {{ formatBytes(l.total_bytes) }}</div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <h2 class="h5">Since romArr started</h2>
    <div class="row g-3 mb-4">
      <div v-for="c in stats.counters" :key="c.key" class="col-6 col-md-4 col-xl-3">
        <div class="card h-100">
          <div class="card-body">
            <div class="stat-label">{{ c.label }}</div>
            <div class="stat-value">{{ show(c.key, c.value) }}</div>
          </div>
        </div>
      </div>
    </div>

    <h2 class="h5">Romsets</h2>
    <div class="table-responsive">
      <table class="table align-middle">
        <thead>
          <tr>
            <th scope="col">Romset</th>
            <th scope="col">Library</th>
            <th scope="col" class="text-end">Owned / wanted</th>
            <th scope="col" class="text-end">Files</th>
            <th scope="col" class="text-end">Size</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in stats.romsets" :key="r.id">
            <th scope="row" class="fw-medium"><RouterLink :to="`/romsets/${r.id}`">{{ r.name }}</RouterLink></th>
            <td class="text-body-secondary">{{ r.library }}</td>
            <td class="text-end">{{ r.owned.toLocaleString() }} / {{ r.wanted.toLocaleString() }}</td>
            <td class="text-end">{{ r.files.toLocaleString() }}</td>
            <td class="text-end">{{ formatBytes(r.bytes) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>
</template>
