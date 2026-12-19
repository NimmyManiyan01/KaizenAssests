import { defineConfig } from "@lovable.dev/vite-tanstack-config";

export default (defineConfig as any)({
  vite: {
    build: {
      target: "node20",
    },
    ssr: {
      noExternal: true,
    },
    server: {
      port: 5173,
      strictPort: true,
      host: "127.0.0.1",
      proxy: {
        "/api": { target: "http://127.0.0.1:8000", changeOrigin: true },
        "/health": { target: "http://127.0.0.1:8000", changeOrigin: true },
      },
    },
    resolve: {
      tsconfigPaths: true,
    },
  },
  nitro: {
    preset: "node-server",
  },
  tanstackStart: {
    // Redirect TanStack Start's bundled server entry to src/server.ts (our SSR error wrapper).
    // nitro/vite builds from this
    server: { entry: "server" },
  },
});
