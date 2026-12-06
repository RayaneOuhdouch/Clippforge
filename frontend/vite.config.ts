import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
        // Forward Range, Content-Range and other headers verbatim so that
        // the HTML5 <video> element can seek inside the source stream.
        configure(proxy) {
          proxy.on("proxyReq", (proxyReq, req) => {
            // Vite strips some hop-by-hop headers; put Range back.
            const range = req.headers["range"];
            if (range) {
              proxyReq.setHeader("Range", range);
            }
          });
          proxy.on("proxyRes", (proxyRes) => {
            // Allow the browser to see Content-Range for 206 responses.
            const cr = proxyRes.headers["content-range"];
            if (cr) {
              proxyRes.headers["access-control-expose-headers"] = "Content-Range";
            }
          });
        },
      },
    },
  },
});