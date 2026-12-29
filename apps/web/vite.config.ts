import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: mode === 'auth-dev' ? 5174 : 5173,
    strictPort: true,
    proxy: {
      '/api': {
        target: mode === 'auth-dev' ? 'http://127.0.0.1:8001' : 'http://127.0.0.1:8000',
        rewrite: path => path.replace(/^\/api(?=\/health)/, ''),
      },
    },
  },
}))
