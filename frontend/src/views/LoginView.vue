<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'

const route = useRoute()
const router = useRouter()
const password = ref('')
const error = ref<string | null>(null)
const busy = ref(false)

async function login() {
  busy.value = true
  error.value = null
  try {
    await api.post('/auth/login', { password: password.value })
    const next = typeof route.query.next === 'string' && route.query.next.startsWith('/') ? route.query.next : '/'
    router.replace(next === '/login' ? '/' : next)
  } catch (e) {
    error.value = (e as Error).message
    password.value = ''
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="mx-auto mt-5" style="max-width: 22rem">
    <div class="login-brand fs-2 mb-4 text-center">rom<span>Arr</span></div>
    <form class="card card-body" @submit.prevent="login">
      <h1 class="h5">Log in</h1>
      <div v-if="error" class="alert alert-danger py-2 small" role="alert">{{ error }}</div>
      <label for="password" class="form-label small">Password</label>
      <input id="password" v-model="password" type="password" class="form-control mb-3" autocomplete="current-password" required autofocus />
      <button class="btn btn-primary" type="submit" :disabled="busy">Log in</button>
    </form>
    <p class="small text-body-secondary mt-3">
      Forgot it? Run <code>docker compose exec romarr romarr reset-password</code> on the server.
    </p>
  </div>
</template>
