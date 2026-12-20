<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'
import { api, type UnmatchedPage } from './api'
import { usePolling } from './polling'
import DialogHost from './components/DialogHost.vue'

const route = useRoute()
const router = useRouter()
const search = ref('')

const unmatched = ref(0)
usePolling(async () => {
  if (route.meta.bare) return
  unmatched.value = (await api.get<UnmatchedPage>('/unmatched?limit=1&suggest=false')).total
}, 15000)

const nav = [
  { to: '/', label: 'Overview' },
  { to: '/import', label: 'Import' },
  { to: '/unmatched', label: 'Unmatched' },
  { to: '/patches', label: 'Patches' },
  { to: '/collections', label: 'Collections' },
  { to: '/export', label: 'Export' },
  { to: '/sync', label: 'Sync' },
  { to: '/stats', label: 'Stats' },
  { to: '/activity', label: 'Activity' },
  { to: '/settings', label: 'Settings' },
  { to: '/system', label: 'System' },
]

// Any API call answered with 401 (a password is set and this browser isn't logged in).
function toLogin() {
  if (route.path !== '/login') router.push({ path: '/login', query: { next: route.fullPath } })
}
onMounted(() => window.addEventListener('romarr:login', toLogin))
onUnmounted(() => window.removeEventListener('romarr:login', toLogin))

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
  <DialogHost />
  <main v-if="route.meta.bare" class="content mx-auto"><RouterView /></main>
  <div v-else class="d-flex flex-wrap min-vh-100">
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
          <span v-if="item.to === '/unmatched' && unmatched" class="badge rounded-pill text-bg-warning ms-1">
            {{ unmatched }}<span class="visually-hidden"> files waiting</span>
          </span>
        </RouterLink>
      </div>
    </nav>
    <main class="content">
      <RouterView :key="route.path" />
    </main>
  </div>
</template>
