<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api, type SystemStatus } from '../api'

const status = ref<SystemStatus | null>(null)
const error = ref<string | null>(null)

async function load() {
  try {
    status.value = await api.get<SystemStatus>('/system/status')
    error.value = null
  } catch (e) {
    error.value = (e as Error).message
  }
}

onMounted(load)
</script>

<template>
  <div class="d-flex flex-wrap gap-2 align-items-center mb-4">
    <h1 class="h3 mb-0 me-auto">System</h1>
    <button class="btn btn-outline-secondary" type="button" @click="load">Refresh</button>
    <a class="btn btn-outline-secondary" href="/api/system/logs">Download logs</a>
  </div>

  <div v-if="error" class="alert alert-danger">{{ error }}</div>

  <template v-if="status">
    <section class="card mb-4">
      <div class="card-body">
        <h2 class="h5">Status</h2>
        <dl class="row mb-0">
          <dt class="col-sm-3 fw-normal text-body-secondary">romArr</dt>
          <dd class="col-sm-9">{{ status.version }} (Python {{ status.python }})</dd>
          <dt class="col-sm-3 fw-normal text-body-secondary">Database</dt>
          <dd class="col-sm-9">
            <span v-if="status.database_ok" class="text-success-emphasis">Connected</span>
            <span v-else class="text-danger-emphasis">Not reachable</span>
            <span v-if="status.database_version" class="text-body-secondary"> · PostgreSQL {{ status.database_version }}</span>
          </dd>
          <dt class="col-sm-3 fw-normal text-body-secondary">Config folder</dt>
          <dd class="col-sm-9">
            <span class="font-monospace">{{ status.config_dir }}</span>
            <span v-if="!status.config_dir_writable" class="text-danger-emphasis"> · not writable: logs and backups won't be saved</span>
          </dd>
        </dl>
      </div>
    </section>

    <section class="card">
      <div class="card-body">
        <h2 class="h5">External tools</h2>
        <div class="table-responsive">
          <table class="table align-middle mb-0">
            <thead>
              <tr>
                <th scope="col">Tool</th>
                <th scope="col">Status</th>
                <th scope="col">Version</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="tool in status.tools" :key="tool.name">
                <th scope="row" class="font-monospace fw-medium">{{ tool.name }}</th>
                <td>
                  <span v-if="tool.available" class="text-success-emphasis">Found</span>
                  <span v-else-if="tool.optional" class="text-body-secondary">Not installed (optional)</span>
                  <span v-else class="text-warning">Not found</span>
                </td>
                <td class="text-body-secondary">{{ tool.version ?? '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>
  </template>
</template>
