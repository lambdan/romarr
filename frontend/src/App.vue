<script setup lang="ts">
import { RouterLink, RouterView } from 'vue-router'

const nav = [
  { to: '/', label: 'Overview' },
  { to: '/activity', label: 'Activity' },
  { to: '/settings', label: 'Settings' },
  { to: '/system', label: 'System' },
]
</script>

<template>
  <div class="d-flex flex-wrap min-vh-100">
    <nav class="sidebar" aria-label="Main">
      <div class="brand">rom<span>Arr</span></div>
      <div class="nav flex-column gap-1">
        <RouterLink
          v-for="item in nav"
          :key="item.to"
          :to="item.to"
          class="nav-link"
          active-class=""
          exact-active-class="active"
        >
          {{ item.label }}
        </RouterLink>
      </div>
    </nav>
    <main class="content">
      <RouterView />
    </main>
  </div>
</template>
