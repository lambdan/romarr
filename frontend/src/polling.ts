import { onMounted, onUnmounted } from 'vue'

/** Calls `load` on mount and then every `ms` while the page is visible. */
export function usePolling(load: () => Promise<void>, ms: number) {
  let timer: number | undefined
  const tick = async () => {
    if (document.visibilityState === 'visible') {
      try {
        await load()
      } catch {
        // the page shows its own error state; keep polling
      }
    }
    timer = window.setTimeout(tick, ms)
  }
  onMounted(tick)
  onUnmounted(() => window.clearTimeout(timer))
}
