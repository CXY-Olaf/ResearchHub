import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import runtime from '../config/runtime.json' with { type: 'json' }

export default defineConfig({
  plugins: [react()],
  server: { port: runtime.web_port, strictPort: true, host: '127.0.0.1', proxy: { '/api': `http://127.0.0.1:${runtime.dev_api_port}` } },
  preview: { port: runtime.web_port, strictPort: true, host: '127.0.0.1' },
  build: { sourcemap: false },
})
