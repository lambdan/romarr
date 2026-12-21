<script setup lang="ts">
import { ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { api, type ImportHistory, type ImportResultKind } from '../api'
import { formatBytes, formatTime } from '../format'
import { usePolling } from '../polling'

const props = defineProps<{ limit?: number; jobId?: number | null }>()

const history = ref<ImportHistory | null>(null)
const filter = ref<ImportResultKind | ''>('')
const error = ref<string | null>(null)

const labels: Record<ImportResultKind, { text: string; cls: string }> = {
  imported: { text: 'Imported', cls: 'text-success-emphasis' },
  partial: { text: 'Partly imported', cls: 'text-info-emphasis' },
  duplicate: { text: 'Already owned', cls: 'text-body-secondary' },
  sheet: { text: 'Cue kept', cls: 'text-body-secondary' },
  unmatched: { text: 'Unmatched', cls: 'text-warning' },
  failed: { text: 'Failed', cls: 'text-danger-emphasis' },
}

async function load() {
  const params = new URLSearchParams({ limit: String(props.limit ?? 50) })
  if (filter.value) params.set('result', filter.value)
  if (props.jobId) params.set('job_id', String(props.jobId))
  try {
    history.value = await api.get<ImportHistory>(`/import/history?${params}`)
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
}

watch([filter, () => props.jobId], load)
usePolling(load, 5000)
defineExpose({ load })
</script>

<template>
  <div>
    <div class="d-flex flex-wrap gap-2 align-items-center mb-2">
      <span class="small text-body-secondary me-auto">
        <template v-if="history">{{ history.total.toLocaleString() }} files</template>
      </span>
      <label for="history-filter" class="visually-hidden">Show</label>
      <select id="history-filter" v-model="filter" class="form-select form-select-sm w-auto">
        <option value="">All results</option>
        <option v-for="(l, key) in labels" :key="key" :value="key">{{ l.text }}</option>
      </select>
    </div>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="history && history.items.length" class="table-responsive">
      <table class="table table-sm align-middle">
        <thead>
          <tr>
            <th scope="col">When</th>
            <th scope="col" style="min-width: 18rem">File</th>
            <th scope="col" class="text-end">Size</th>
            <th scope="col">Result</th>
            <th scope="col">Game</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="e in history.items" :key="e.id">
            <td class="text-nowrap text-body-secondary small">{{ formatTime(e.created_at) }}</td>
            <td class="text-break">
              {{ e.name }}
              <div v-if="e.source === 'upload'" class="small text-body-secondary">Uploaded in the browser</div>
              <div v-else-if="['rematch', 'bulk_rematch'].includes(e.source)" class="small text-body-secondary">
                Matched after a DAT import: {{ e.source_path }}
              </div>
              <div v-else class="small text-body-secondary font-monospace text-break">{{ e.source_path }}</div>
            </td>
            <td class="text-end text-nowrap small">{{ formatBytes(e.size) }}</td>
            <td class="text-nowrap">
              <span :class="labels[e.result].cls">{{ labels[e.result].text }}</span>
              <div v-if="e.message && e.result !== 'duplicate'" class="small text-body-secondary text-wrap">{{ e.message }}</div>
            </td>
            <td>
              <RouterLink v-if="e.game" :to="`/games/${e.game.id}`">{{ e.game.name }}</RouterLink>
              <div v-if="e.romset" class="small text-body-secondary">{{ e.romset.name }}</div>
              <RouterLink v-if="e.result === 'unmatched' && !['bulk_scan', 'bulk_rematch', 'rematch'].includes(e.source)" to="/unmatched" class="small">Unmatched queue</RouterLink>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else-if="history" class="text-body-secondary">Nothing imported yet.</p>
  </div>
</template>
