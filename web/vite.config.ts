import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // 构建时间戳：Electron 窗口会缓存旧 bundle，出问题时先确认跑的是哪一版。
  define: {
    __BUILD_TS__: JSON.stringify(new Date().toISOString()),
  },
  // 构建时间戳：Electron 窗口会缓存旧 bundle，出问题时先确认跑的是哪一版。
  define: {
    __BUILD_TS__: JSON.stringify(new Date().toISOString()),
  },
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
      input: {
        main: "index.html",
        ui: "ui.html",
      },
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
