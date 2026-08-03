import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

const root = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  // Tailwind v4 runs as a Vite plugin — there is no tailwind.config.js and no
  // PostCSS step. The theme itself lives in src/index.css under `@theme`, which
  // keeps the design tokens and the utilities that consume them in one file.
  plugins: [react(), tailwindcss()],
  resolve: {
    // `@/` is the shadcn convention and every generated component assumes it.
    // Declared here AND in tsconfig.json: Vite resolves it at build time, the
    // tsconfig entry is what gives editors go-to-definition.
    alias: { '@': path.resolve(root, 'src') },
  },
  build: {
    rollupOptions: {
      output: {
        // recharts (plus its d3 dependencies) is roughly half the bundle and
        // never changes between edits. Splitting it out keeps the app chunk
        // small enough to re-download instantly while iterating on a panel.
        manualChunks: {
          charts: ['recharts'],
          react: ['react', 'react-dom', 'react-router-dom'],
        },
      },
    },
  },
  server: {
    port: 5173,
    // Without this, Vite binds only what `localhost` resolves to — on Windows
    // that is `::1` alone, so http://127.0.0.1:5173 is refused and the page
    // comes up blank. Binding the v4 loopback explicitly makes both URLs work
    // while still refusing anything off this machine.
    host: '127.0.0.1',
    proxy: {
      // The backend is local-only (no hosted APIs anywhere in this project),
      // so the dev server proxies both REST and the WebSocket to it.
      '/api': 'http://127.0.0.1:8000',
      '/ws': { target: 'ws://127.0.0.1:8000', ws: true },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/__tests__/setup.js',
  },
});
