<script setup lang="ts">
import { computed } from 'vue'
import type { RomsetCounts } from '../api'

const props = defineProps<{ counts: RomsetCounts; height?: number }>()
const percent = computed(() =>
  props.counts.wanted ? Math.floor((props.counts.owned / props.counts.wanted) * 100) : 0,
)
const color = computed(() =>
  props.counts.wanted && props.counts.owned === props.counts.wanted
    ? 'bg-success'
    : percent.value >= 50
      ? 'bg-primary'
      : 'bg-warning',
)
</script>

<template>
  <div
    class="progress"
    role="progressbar"
    :style="{ height: `${height ?? 8}px` }"
    :aria-valuenow="percent"
    aria-valuemin="0"
    aria-valuemax="100"
    :aria-label="`${counts.owned} of ${counts.wanted} wanted games owned`"
  >
    <div class="progress-bar" :class="color" :style="{ width: `${percent}%` }"></div>
  </div>
</template>
