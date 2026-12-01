import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'path';

const isVercel = process.env.VERCEL === '1' || process.env.BUILD_TARGET?.trim() === 'vercel';
const backendProxyTarget = process.env.VITE_BACKEND_PROXY_TARGET || 'http://127.0.0.1:8000';

export default defineConfig(({ command }) => ({
  plugins: [react()],
  base: command === 'serve' || isVercel ? '/' : (process.env.VITE_BASE_PATH || '/static/dist/'),
  build: {
    outDir: isVercel ? 'dist' : path.resolve(import.meta.dirname, '../deepvision_django/static/dist'),
    emptyOutDir: true,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules/react') || id.includes('node_modules/react-dom')) {
            return 'vendor';
          }
          if (id.includes('translations_en') || id.includes('i18nContext') || id.includes('/i18n/languages')) {
            return 'i18n';
          }
        },
      },
    },
  },
  server: {
    port: 3000,
    proxy: {
      '/api': backendProxyTarget,
      '/cameras': backendProxyTarget,
      '/recordings': backendProxyTarget,
      '/evidence': backendProxyTarget,
      '/alerts': backendProxyTarget,
      '/notifications': backendProxyTarget,
      '/health': backendProxyTarget,
      '/static': backendProxyTarget,
    },
  },
}));
