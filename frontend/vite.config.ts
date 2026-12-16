import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The API is proxied under /api so the page and the audio data come from the same origin.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    // The project may live on a network drive, where file-change events do not arrive: poll instead.
    watch: { usePolling: true, interval: 400 },
    proxy: {
      '/api': {
        target: process.env.SINGLAB_API_URL ?? 'http://127.0.0.1:8001',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})
