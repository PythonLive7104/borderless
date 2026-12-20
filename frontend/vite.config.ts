import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import path from "path";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(__dirname, "src") } },
  build: {
    rollupOptions: {
      output: {
        // Vendor code changes far less often than ours, so splitting it keeps it
        // cached across deploys, and recharts (the heaviest) stays off every page
        // except the ones that draw charts.
        manualChunks(id) {
          if (!id.includes("node_modules")) return;
          if (/recharts|d3-|victory-vendor/.test(id)) return "charts";
          if (/react-router|@remix-run/.test(id)) return "router";
          if (/[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/.test(id)) return "react";
          if (/@tanstack/.test(id)) return "query";
        },
      },
    },
  },
  server: {
    host: true,
    port: 5173,
    proxy: { "/api": { target: "http://backend:8000", changeOrigin: true } },
  },
});
