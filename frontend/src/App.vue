<script setup lang="ts">
import { ref, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()
const search = ref('')

const nav = [
  { to: '/', label: 'Overview' },
  { to: '/activity', label: 'Activity' },
  { to: '/settings', label: 'Settings' },
  { to: '/system', label: 'System' },
]

function submitSearch() {
  const q = search.value.trim()
  if (q) router.push({ path: '/search', query: { q } })
}

watch(
  () => route.query.q,
  (q) => {
    if (route.path === '/search') search.value = String(q ?? '')
  },
  { immediate: true },
)
</script>

<template>
  <div class="d-flex flex-wrap min-vh-100">
    <nav class="sidebar" aria-label="Main">
      <div class="brand">rom<span>Arr</span></div>
      <form role="search" class="mb-3 px-1" @submit.prevent="submitSearch">
        <label for="global-search" class="visually-hidden">Search games or checksums</label>
        <input id="global-search" v-model="search" class="form-control form-control-sm" type="search" placeholder="Search games, CRC…" />
      </form>
      <div class="nav flex-column gap-1">
        <RouterLink
          v-for="item in nav"
          :key="item.to"
          :to="item.to"
          class="nav-link"
          :class="{ active: route.meta.nav === item.to }"
        >
          {{ item.label }}
        </RouterLink>
      </div>
    </nav>
    <main class="content">
      <RouterView :key="route.path" />
    </main>
  </div>
</template>
