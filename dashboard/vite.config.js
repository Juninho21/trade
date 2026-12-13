import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Em dev o dashboard roda no Vite (5173) e fala com o proxy (8000).
// Em produção o proxy serve o build estático, então /api é mesma origem.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: true },
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
  },
});
