<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import { formatBytes } from '../format'

type Verdict = 'useful' | 'have' | 'junk' | 'unreadable'
interface Tally {
  files: number
  bytes: number
}
interface Folder {
  folder: string
  files: number
  bytes: number
  by_verdict: Record<Verdict, number>
}
interface Report {
  root: string
  totals: Record<Verdict, Tally>
  folders: Folder[]
  folders_total: number
  junk_types: (Tally & { ext: string })[]
}

const props = defineProps<{ jobId: number }>()
const report = ref<Report | null>(null)
const error = ref<string | null>(null)
const showAll = ref(false)

const verdicts: { key: Verdict; label: string; hint: string }[] = [
  { key: 'useful', label: 'Useful', hint: 'had games you were missing (now imported)' },
  { key: 'have', label: 'Already had', hint: 'only games already in your library' },
  { key: 'junk', label: 'Junk', hint: 'matches no game in your romsets' },
  { key: 'unreadable', label: 'Unreadable', hint: 'broken archives, read errors' },
]
const folders = computed(() => (showAll.value ? report.value?.folders : report.value?.folders.slice(0, 15)) ?? [])

function share(f: Folder, v: Verdict) {
  return f.bytes ? Math.round((f.by_verdict[v] / f.bytes) * 100) : 0
}

onMounted(async () => {
  try {
    report.value = await api.get<Report>(`/import/bulk/${props.jobId}/report`)
  } catch (e) {
    error.value = (e as Error).message
  }
})
</script>

<template>
  <div class="mt-3">
    <div v-if="error" class="alert alert-danger small">{{ error }}</div>
    <div v-else-if="!report" class="small text-body-secondary">Loading report…</div>
    <template v-else>
      <p class="small text-body-secondary mb-2">
        Every file in the folder (an archive counts as one file). Anything useful is in your library now, so once
        you're happy you can delete the folder yourself.
        <a :href="`/api/import/bulk/${jobId}/report.csv`" download>Download the full list (CSV)</a>
      </p>
      <div class="row g-2 mb-3">
        <div v-for="v in verdicts" :key="v.key" class="col-6 col-lg-3">
          <div class="border rounded p-2 h-100">
            <div class="small text-body-secondary">{{ v.label }}</div>
            <div class="fs-5">{{ report.totals[v.key].files.toLocaleString() }} <span class="small text-body-secondary">files</span></div>
            <div class="small">{{ formatBytes(report.totals[v.key].bytes) }}</div>
            <div class="small text-body-secondary">{{ v.hint }}</div>
          </div>
        </div>
      </div>

      <h3 class="h6">Folders, most junk first</h3>
      <div class="table-responsive">
        <table class="table table-sm small align-middle">
          <thead>
            <tr>
              <th scope="col">Folder</th>
              <th scope="col" class="text-end">Files</th>
              <th scope="col" class="text-end">Size</th>
              <th scope="col" class="text-end">Useful</th>
              <th scope="col" class="text-end">Already had</th>
              <th scope="col" class="text-end">Junk</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="f in folders" :key="f.folder">
              <td class="font-monospace text-break">{{ f.folder || '(top level)' }}</td>
              <td class="text-end">{{ f.files.toLocaleString() }}</td>
              <td class="text-end text-nowrap">{{ formatBytes(f.bytes) }}</td>
              <td class="text-end">{{ share(f, 'useful') }}%</td>
              <td class="text-end">{{ share(f, 'have') }}%</td>
              <td class="text-end">{{ share(f, 'junk') }}%</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="small text-body-secondary">
        Percentages are of the folder's size (files directly in it).
        <button v-if="!showAll && report.folders.length > 15" class="btn btn-link btn-sm p-0 align-baseline" type="button" @click="showAll = true">
          Show {{ report.folders.length }} folders
        </button>
        <template v-if="report.folders_total > report.folders.length">
          {{ report.folders_total - report.folders.length }} more folders are in the CSV.
        </template>
      </p>

      <template v-if="report.junk_types.length">
        <h3 class="h6">Junk by file type</h3>
        <ul class="list-inline small mb-0">
          <li v-for="t in report.junk_types" :key="t.ext" class="list-inline-item border rounded px-2 py-1 mb-1">
            <span class="font-monospace">{{ t.ext }}</span> · {{ t.files.toLocaleString() }} · {{ formatBytes(t.bytes) }}
          </li>
        </ul>
      </template>
    </template>
  </div>
</template>
