<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { api, type Job } from '../api'

interface PlannedChange {
  game_id: number
  game: string
  moves: { from: string; to: string }[]
  rebuild: boolean
}
interface ChangePlan {
  total: number
  items: PlannedChange[]
}

const props = defineProps<{ romsetId: number; format: string }>()
const emit = defineEmits<{ changed: [] }>()

const renames = ref<ChangePlan | null>(null)
const repack = ref<ChangePlan | null>(null)
const showRenames = ref(false)
const busy = ref<string | null>(null)
const message = ref<string | null>(null)
const error = ref<string | null>(null)

async function load() {
  try {
    ;[renames.value, repack.value] = await Promise.all([
      api.get<ChangePlan>(`/romsets/${props.romsetId}/renames`),
      api.get<ChangePlan>(`/romsets/${props.romsetId}/repack`),
    ])
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function run(what: string, url: string, body: object = {}) {
  busy.value = what
  error.value = message.value = null
  try {
    let job = await api.post<Job>(url, body)
    while (job.status === 'queued' || job.status === 'running') {
      await new Promise((r) => setTimeout(r, 1000))
      job = await api.get<Job>(`/jobs/${job.id}`)
    }
    if (job.status === 'failed') error.value = job.error
    else message.value = job.message
    await load()
    emit('changed')
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = null
  }
}

function shortPath(p: string) {
  return p.split('/').slice(1).join('/')
}

watch(() => [props.romsetId, props.format], load)
onMounted(load)
defineExpose({ load })
</script>

<template>
  <div v-if="error" class="alert alert-danger py-2 small">{{ error }}</div>
  <div v-if="message" class="alert alert-success py-2 small">{{ message }}</div>

  <div v-if="renames?.total" class="alert alert-info py-2 small">
    <div class="d-flex flex-wrap gap-2 align-items-center">
      <span class="me-auto">
        {{ renames.total.toLocaleString() }} {{ renames.total === 1 ? 'game has' : 'games have' }} a new name in the DAT:
        {{ renames.total === 1 ? 'its files' : 'their files' }} can be renamed to match.
      </span>
      <button class="btn btn-sm btn-outline-light" type="button" :aria-expanded="showRenames" @click="showRenames = !showRenames">
        {{ showRenames ? 'Hide preview' : 'Preview' }}
      </button>
      <button class="btn btn-sm btn-primary" type="button" :disabled="!!busy" @click="run('rename', `/romsets/${romsetId}/renames`)">
        {{ busy === 'rename' ? 'Renaming…' : 'Rename files' }}
      </button>
    </div>
    <ul v-if="showRenames" class="list-unstyled font-monospace mt-2 mb-0">
      <li v-for="c in renames.items" :key="c.game_id" class="mb-1 text-break">
        <template v-for="m in c.moves" :key="m.from">
          <div>{{ shortPath(m.from) }}</div>
          <div class="ms-3">→ {{ shortPath(m.to) }}</div>
        </template>
        <div v-if="c.rebuild" class="ms-3 text-body-secondary">zip rebuilt: the file names inside change too</div>
      </li>
      <li v-if="renames.total > renames.items.length" class="text-body-secondary">…and {{ renames.total - renames.items.length }} more</li>
    </ul>
  </div>

  <div v-if="repack?.total" class="alert alert-info py-2 small d-flex flex-wrap gap-2 align-items-center">
    <span class="me-auto">
      {{ repack.total.toLocaleString() }} owned {{ repack.total === 1 ? 'game is' : 'games are' }} stored in another format
      than this romset's. Repacking converts them; the old files go to the recycle bin.
    </span>
    <button class="btn btn-sm btn-primary" type="button" :disabled="!!busy" @click="run('repack', `/romsets/${romsetId}/repack`)">
      {{ busy === 'repack' ? 'Repacking…' : `Repack ${repack.total.toLocaleString()} games` }}
    </button>
  </div>
</template>
