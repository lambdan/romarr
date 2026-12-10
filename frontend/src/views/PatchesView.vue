<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { api, uploadPatch, type RomPatch, type Romset } from '../api'
import PatchCard from '../components/PatchCard.vue'

const patches = ref<RomPatch[] | null>(null)
const romsets = ref<Romset[]>([])
const error = ref<string | null>(null)
const customRomsets = computed(() => romsets.value.filter((r) => r.kind === 'custom'))

async function load() {
  ;[patches.value, romsets.value] = await Promise.all([api.get<RomPatch[]>('/patches'), api.get<Romset[]>('/romsets')])
}

async function onUpload(event: Event) {
  const input = event.target as HTMLInputElement
  const files = [...(input.files ?? [])]
  input.value = ''
  error.value = null
  for (const f of files) {
    try {
      await uploadPatch(f)
    } catch (e) {
      error.value = `${f.name}: ${(e as Error).message}`
    }
  }
  await load()
}

onMounted(load)
</script>

<template>
  <div class="d-flex flex-wrap gap-2 align-items-center mb-2">
    <h1 class="h3 mb-0 me-auto">Patches</h1>
    <label class="btn btn-primary mb-0">
      Add patches…
      <input type="file" class="visually-hidden" multiple accept=".ips,.bps,.ups,.xdelta,.vcdiff" @change="onUpload" />
    </label>
  </div>
  <p class="text-body-secondary small mb-4">
    Hacks and translations: upload an IPS, BPS, UPS or xdelta patch and romArr applies it to a game you own. The result
    goes into a custom romset like any other game; the patch is kept so you can apply it again. BPS and UPS patches say
    which file they're for, so the right game is found for you.
  </p>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>
  <div v-if="patches && patches.length && !customRomsets.length" class="alert alert-info small">
    Patched games go into a custom romset: <RouterLink to="/romsets/add">create one</RouterLink> first (eg "GBA Hacks").
  </div>
  <PatchCard v-for="p in patches ?? []" :key="p.id" :patch="p" :custom-romsets="customRomsets" @changed="load" />
  <p v-if="patches && !patches.length" class="text-body-secondary">No patches yet.</p>
</template>
