/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        // Shared Sales Web + Admin Web palette. These mirror the
        // `--th-*` CSS variables in src/styles/design-tokens.css, which
        // are themselves copied from what Admin Web actually renders.
        // Always reference `th-*` (or the token) for Sales Copilot work.
        th: {
          bg: '#020617',
          header: '#0f172a',
          surface: {
            1: '#1e293b',
            2: '#334155',
          },
          border: {
            DEFAULT: '#1e293b',
            strong: '#334155',
          },
          text: {
            DEFAULT: '#f1f5f9',
            strong: '#ffffff',
            muted: '#94a3b8',
            faint: '#64748b',
          },
          primary: {
            DEFAULT: '#2563eb',
            hover: '#1d4ed8',
            soft: 'rgba(37, 99, 235, 0.14)',
          },
          accent: {
            DEFAULT: '#06b6d4',
            text: '#22d3ee',
          },
          success: '#10b981',
          warning: '#f59e0b',
          danger: {
            DEFAULT: '#ef4444',
            text: '#f87171',
          },
        },

        // Legacy aliases — kept so older components keep compiling.
        // Do not use these for new Sales Copilot work.
        primary: {
          50: '#f8fafc',
          100: '#f1f5f9',
          200: '#e2e8f0',
          700: '#334155',
          800: '#1e293b',
          900: '#0f172a',
        },
        tech: {
          blue: '#2563eb',
          cyan: '#06b6d4',
          indigo: '#4f46e5',
        },
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'sans-serif'],
      },
      keyframes: {
        'pop-in': {
          '0%': { opacity: '0', transform: 'translateY(6px) scale(0.98)' },
          '100%': { opacity: '1', transform: 'translateY(0) scale(1)' },
        },
      },
      animation: {
        'pop-in': 'pop-in 140ms ease-out',
      },
    },
  },
  plugins: [],
};