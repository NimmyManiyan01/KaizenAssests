import { defineConfig } from "vitest/config";
import { fileURLToPath } from "node:url";

export default defineConfig({
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  test: {
    pool: "forks",
    fileParallelism: false,
    environment: "jsdom",
    setupFiles: ["./tests/setup.ts"],
    include: ["tests/**/*.test.tsx", "tests/**/*.test.ts"],
    exclude: ["tests/e2e/**", "node_modules/**"],
    clearMocks: true,
    server: {
      deps: {
        external: ["undici"],
        inline: [/html-encoding-sniffer/, /@exodus\/bytes/],
      },
    },
  },
});
