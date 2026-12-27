import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const name = readFileSync(new URL('../app/appname.txt', import.meta.url), 'utf8').trim()

export default defineConfig({
  define: { __APP_NAME__: JSON.stringify(name) },
  plugins: [react()],
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8765',
      '/events': 'http://127.0.0.1:8765',
      '/open': 'http://127.0.0.1:8765',
    },
  },
})
