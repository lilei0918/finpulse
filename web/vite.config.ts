import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  base: "/",
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8765",
      "/ws": { target: "ws://127.0.0.1:8765", ws: true },
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    rollupOptions: {
      output: {
        // 主包 764KB 里一半是图表/虚拟滚动库；拆出来让首次加载与升级缓存更稳。
        manualChunks: {
          react: ["react", "react-dom", "zustand"],
          charts: ["lightweight-charts"],
          virtual: ["@tanstack/react-virtual"],
          icons: ["lucide-react"],
        },
      },
    },
  },
});
