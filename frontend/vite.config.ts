import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    // `romarr run` listens on 6464; the dev server forwards API calls to it.
    proxy: { '/api': 'http://localhost:6464' },
  },
})
