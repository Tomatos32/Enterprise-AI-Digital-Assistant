import { defineConfig, loadEnv } from 'vite';
import vue from '@vitejs/plugin-vue';
import net from 'net';

const DEFAULT_API_PROXY_TARGET = 'http://127.0.0.1:8000';

function parseValidHttpUrl(raw) {
  if (typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return trimmed.replace(/\/+$/, '');
    }
  } catch {
    return null;
  }
  return null;
}

function parseValidPort(raw) {
  if (typeof raw !== 'string' && typeof raw !== 'number') return null;
  const text = String(raw).trim();
  if (!/^\d+$/.test(text)) return null;
  const port = Number.parseInt(text, 10);
  if (!Number.isInteger(port) || port < 1 || port > 65535) return null;
  return port;
}

function resolveApiProxyTarget(mode) {
  const env = loadEnv(mode || 'development', process.cwd(), '');
  const explicitTarget =
    parseValidHttpUrl(process.env.VITE_API_PROXY_TARGET) ||
    parseValidHttpUrl(env.VITE_API_PROXY_TARGET);
  if (explicitTarget) {
    return explicitTarget;
  }

  const backendPort =
    parseValidPort(process.env.BACKEND_PORT) ??
    parseValidPort(env.BACKEND_PORT);
  if (backendPort !== null) {
    return `http://127.0.0.1:${backendPort}`;
  }

  return DEFAULT_API_PROXY_TARGET;
}

function isPortAvailable(port) {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.once('error', () => resolve(false));
    server.once('listening', () => {
      server.close(() => resolve(true));
    });
    server.listen(port, '127.0.0.1');
  });
}

async function resolveSafePort(candidatePorts) {
  for (const p of candidatePorts) {
    if (await isPortAvailable(p)) {
      return p;
    }
  }
  return 30010;
}

export default defineConfig(async ({ mode }) => {
  // Probes ports to bypass Windows Hyper-V / WinNAT dynamic exclusion ranges (EACCES)
  // Priority: 3001 (user preferred) -> 3000 -> 30010 / 30001 (immune to kernel ranges) -> 8081
  const port = await resolveSafePort([3001, 3000, 30010, 30001, 8081, 5173]);
  const apiProxyTarget = resolveApiProxyTarget(mode);

  return {
    plugins: [vue()],
    server: {
      port,
      strictPort: false,
      proxy: {
        '/api': {
          target: apiProxyTarget,
          changeOrigin: true,
          ws: true,
        },
      },
    },
  };
});
