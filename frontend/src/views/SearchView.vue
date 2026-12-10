<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { api, type SearchResult } from '../api'

const route = useRoute()
const q = computed(() => String(route.query.q ?? '').trim())
const result = ref<SearchResult | null>(null)
const error = ref<string | null>(null)

async function load() {
  if (!q.value) {
    result.value = null
    return
  }
  try {
    result.value = await api.get<SearchResult>(`/search?q=${encodeURIComponent(q.value)}`)
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
}

watch(q, load, { immediate: true })
</script>

<template>
  <h1 class="h3 mb-3">Search</h1>
  <div v-if="error" class="alert alert-danger">{{ error }}</div>
  <p v-if="!q" class="text-body-secondary">Search game names, or paste a CRC32, MD5, SHA-1 or SHA-256.</p>
  <template v-else-if="result">
    <p class="text-body-secondary small">
      {{ result.items.length }}{{ result.items.length === 50 ? '+' : '' }}
      {{ result.matched_by === 'checksum' ? 'games with a file matching that checksum' : `results for “${q}”` }}
    </p>
    <div class="list-group">
      <RouterLink
        v-for="hit in result.items"
        :key="hit.id"
        :to="`/games/${hit.id}`"
        class="list-group-item list-group-item-action d-flex flex-wrap gap-2 align-items-center"
      >
        <span class="me-auto">{{ hit.name }}</span>
        <span class="small text-body-secondary">{{ hit.romset_name }}</span>
        <span v-if="hit.owned" class="badge text-bg-success">Owned</span>
      </RouterLink>
    </div>
  </template>
</template>
