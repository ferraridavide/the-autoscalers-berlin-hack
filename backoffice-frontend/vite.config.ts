import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

const rootDir = path.dirname(fileURLToPath(import.meta.url))

function standaloneDevblogRoutePlugin(): Plugin {
  const rewriteDevblog = (
    req: { url?: string },
    _res: unknown,
    next: () => void
  ) => {
    const rawUrl = req.url ?? ''
    const [pathname, search = ''] = rawUrl.split('?')
    const isDevblogPage =
      pathname === '/devblog' ||
      (pathname.startsWith('/devblog/') &&
        !pathname.startsWith('/devblog/screenshots/') &&
        !/\.[a-z0-9]+$/i.test(pathname))

    if (isDevblogPage) {
      req.url = search ? `/devblog.html?${search}` : '/devblog.html'
    }
    next()
  }

  return {
    name: 'standalone-devblog-route',
    configureServer(server) {
      server.middlewares.use(rewriteDevblog)
    },
    configurePreviewServer(server) {
      server.middlewares.use(rewriteDevblog)
    },
  }
}

export default defineConfig({
  plugins: [standaloneDevblogRoutePlugin(), react(), tailwindcss()],
  resolve: {
    alias: {
      '@fixtures': path.resolve(rootDir, '../fixtures'),
    },
  },
  build: {
    assetsDir: 'backoffice-assets',
    rollupOptions: {
      input: {
        main: path.resolve(rootDir, 'index.html'),
        devblog: path.resolve(rootDir, 'devblog.html'),
      },
    },
  },
  server: {
    allowedHosts: true,
    fs: {
      allow: [path.resolve(rootDir, '..')],
    },
    proxy: {
      '/api/v1': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/ws': {
        target: 'ws://127.0.0.1:8000',
        ws: true,
        changeOrigin: true,
      },
      '/health': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/fixtures': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
