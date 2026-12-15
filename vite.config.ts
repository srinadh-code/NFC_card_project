import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv, type Connect, type Plugin } from 'vite'
import { DEFAULT_API_BASE_URL } from './src/lib/api-origin.ts'
import { reviewIdentifier, reviewRedirectUrl, serveReviewRedirect } from './server/review-redirect.ts'

function reviewRedirect(apiBase: string): Plugin {
  const middleware: Connect.NextHandleFunction = (request, response, next) => {
    const url = reviewRedirectUrl(request)
    const identifier = reviewIdentifier(url)
    if (!identifier) return next()
    void serveReviewRedirect(request, response, apiBase, identifier, url.searchParams.get('source'), request.socket.remoteAddress)
  }
  return {
    name: 'review-card-redirect',
    configureServer(server) { server.middlewares.use(middleware) },
    configurePreviewServer(server) { server.middlewares.use(middleware) },
  }
}

// https://vite.dev/config/
export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss(), reviewRedirect(loadEnv(mode, import.meta.dirname).VITE_API_BASE_URL || DEFAULT_API_BASE_URL)],
  server: {
    // Keep the dev origin in sync with Django's FRONTEND_URL for email links.
    strictPort: true,
  },
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, './src'),
    },
  },
}))
