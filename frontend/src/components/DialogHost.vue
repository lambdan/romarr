<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { current } from '../dialog'

const text = ref('')
const field = ref<HTMLInputElement | null>(null)
const okButton = ref<HTMLButtonElement | null>(null)

watch(current, async (req) => {
  text.value = ''
  await nextTick()
  if (req) (req.input ? field.value : okButton.value)?.focus()
})

function ok() {
  const req = current.value
  if (!req || (req.input && !text.value.trim())) return
  req.resolve(req.input ? text.value.trim() : '')
}

function cancel() {
  current.value?.resolve(null)
}
</script>

<template>
  <template v-if="current">
    <div class="modal d-block" tabindex="-1" role="dialog" aria-modal="true" @keydown.esc="cancel" @click.self="cancel">
      <div class="modal-dialog modal-dialog-centered">
        <form class="modal-content" @submit.prevent="ok">
          <div class="modal-body">
            <p class="mb-0" style="white-space: pre-line">{{ current.message }}</p>
            <input v-if="current.input" ref="field" v-model="text" class="form-control mt-3" type="text" />
          </div>
          <div class="modal-footer">
            <button class="btn btn-secondary" type="button" @click="cancel">Cancel</button>
            <button ref="okButton" class="btn btn-primary" type="submit">OK</button>
          </div>
        </form>
      </div>
    </div>
    <div class="modal-backdrop show"></div>
  </template>
</template>
