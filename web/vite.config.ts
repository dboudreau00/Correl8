import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { api } from './mock/server.ts'
export default defineConfig(({ mode }) => ({
  plugins: [react(), ...(mode === 'backend' ? [] : [api])],
  server: {
    port: 5173,
    strictPort: true,
    proxy: mode === 'backend' ? { '/api': process.env.CORREL8_URL || 'http://localhost:8080' } : undefined,
  },
  preview: {
    headers: {
      'Content-Security-Policy':
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; font-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    },
  },
  build: { assetsInlineLimit: 0 },
}))
