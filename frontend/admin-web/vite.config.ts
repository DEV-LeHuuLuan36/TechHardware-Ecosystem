/// <reference types="vitest" />
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'path';

// T1.1: vitest config block. The test suite at src/test/AuthContext.test.tsx
// expects `vitest`, `@testing-library/react`, and `jsdom` to be installed.
// These are added to package.json separately (not in scope of T1.1 backend
// logic), so the config block is dormant until then.
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: 5174,
    host: '127.0.0.1',
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
  },
});
