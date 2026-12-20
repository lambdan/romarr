<script setup lang="ts">
import { ask } from '../dialog'
import { onMounted, ref } from 'vue'
import { api } from '../api'

interface AuthStatus {
  password_required: boolean
  logged_in: boolean
}

const status = ref<AuthStatus | null>(null)
const apiKey = ref('')
const current = ref('')
const next = ref('')
const message = ref<string | null>(null)
const error = ref<string | null>(null)
const copied = ref(false)

async function load() {
  status.value = await api.get<AuthStatus>('/auth/status')
  apiKey.value = (await api.get<{ api_key: string }>('/auth/key')).api_key
}

async function savePassword(remove = false) {
  error.value = message.value = null
  try {
    status.value = await api.post<AuthStatus>('/auth/password', { current: current.value, new: remove ? '' : next.value })
    message.value = status.value.password_required
      ? 'Password set. Other browsers need to log in.'
      : 'Password removed: romArr is open to anyone who can reach it.'
    current.value = next.value = ''
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function regenerate() {
  if (!await ask('Make a new API key? Scripts using the old one stop working.')) return
  apiKey.value = (await api.post<{ api_key: string }>('/auth/key')).api_key
}

async function copy() {
  try {
    await navigator.clipboard.writeText(apiKey.value) // needs HTTPS or localhost
    copied.value = true
    window.setTimeout(() => (copied.value = false), 1500)
  } catch {
    const input = document.getElementById('api-key') as HTMLInputElement
    input.focus()
    input.select() // the user copies it themselves
  }
}

async function logout() {
  await api.post('/auth/logout')
  window.location.href = '/login'
}

onMounted(load)
</script>

<template>
  <section class="card mt-4">
    <div class="card-body">
      <div class="d-flex align-items-center mb-2">
        <h2 class="h5 mb-0 me-auto">Security</h2>
        <button v-if="status?.password_required" class="btn btn-sm btn-outline-secondary" type="button" @click="logout">Log out</button>
      </div>
      <p class="small text-body-secondary">
        Without a password anyone who can reach romArr can use it: fine at home or behind Tailscale. With one,
        browsers log in once (for 30 days) and scripts use the API key.
      </p>
      <div v-if="error" class="alert alert-danger py-2 small">{{ error }}</div>
      <div v-if="message" class="alert alert-success py-2 small">{{ message }}</div>
      <form class="row g-2 align-items-end mb-4" @submit.prevent="savePassword()">
        <div v-if="status?.password_required" class="col-12 col-md-4">
          <label for="pw-current" class="form-label small">Current password</label>
          <input id="pw-current" v-model="current" type="password" class="form-control" autocomplete="current-password" required />
        </div>
        <div class="col-12 col-md-4">
          <label for="pw-new" class="form-label small">{{ status?.password_required ? 'New password' : 'Password' }}</label>
          <input id="pw-new" v-model="next" type="password" class="form-control" autocomplete="new-password" minlength="4" required />
        </div>
        <div class="col-12 col-md-auto d-flex gap-2">
          <button class="btn btn-primary" type="submit">{{ status?.password_required ? 'Change' : 'Set password' }}</button>
          <button v-if="status?.password_required" class="btn btn-outline-danger" type="button" :disabled="!current" @click="savePassword(true)">Remove password</button>
        </div>
      </form>
      <label for="api-key" class="form-label small">API key</label>
      <div class="d-flex flex-wrap gap-2">
        <input id="api-key" :value="apiKey" class="form-control font-monospace w-auto flex-grow-1" readonly aria-describedby="api-key-help" />
        <button class="btn btn-outline-secondary" type="button" @click="copy">{{ copied ? 'Copied' : 'Copy' }}</button>
        <button class="btn btn-outline-secondary" type="button" @click="regenerate">New key</button>
      </div>
      <div id="api-key-help" class="form-text">Send it as the <code>X-Api-Key</code> header or the <code>apikey</code> query parameter.</div>
    </div>
  </section>
</template>
