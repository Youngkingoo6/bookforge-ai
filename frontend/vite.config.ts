import { defineConfig, loadEnv } from 'vite'
import tailwindcss from '@tailwindcss/vite'

const backendPaths = ['/workspace/bookforge', '/workspace/workbench']

export default defineConfig(({mode}) => {
  const devApi = loadEnv(mode, '.', 'BOOKFORGE_').BOOKFORGE_DEV_API
  return {
    plugins: [tailwindcss(), {
      name: 'reload-bookforge-preview',
      configureServer(server) {
        if (!devApi) return
        let reload: ReturnType<typeof setTimeout> | undefined
        server.watcher.add(backendPaths)
        server.watcher.on('all', (_, path) => {
          if (!path.endsWith('.py') || !backendPaths.some(directory => path.startsWith(directory + '/'))) return
          clearTimeout(reload)
          reload = setTimeout(() => server.ws.send({ type: 'full-reload' }), 1500)
        })
        server.httpServer?.once('close', () => clearTimeout(reload))
      },
    }],
    server: {
      host: '127.0.0.1',
      proxy: { '/api': { target: devApi ?? 'http://127.0.0.1:18086', changeOrigin: false } },
    },
  }
})
