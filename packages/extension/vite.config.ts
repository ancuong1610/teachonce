import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { crx } from "@crxjs/vite-plugin";

import manifest from "./manifest.config";

// https://crxjs.dev/vite-plugin
export default defineConfig({
  plugins: [react(), crx({ manifest })],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
      "@teachonce/shared": fileURLToPath(new URL("../shared/src", import.meta.url)),
    },
  },
  build: {
    rollupOptions: {
      input: {
        offscreen: fileURLToPath(
          new URL("./src/offscreen/index.html", import.meta.url),
        ),
        review: fileURLToPath(
          new URL("./src/review/index.html", import.meta.url),
        ),
      },
    },
  },
  server: {
    port: 5174,
    strictPort: true,
    // Chrome loads the content script from a stable HMR origin during dev.
    hmr: {
      port: 5174,
    },
  },
});
