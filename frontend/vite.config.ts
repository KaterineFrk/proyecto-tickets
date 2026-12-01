import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// El navegador solo habla con el origen del frontend; Vite reenvía /api/* a la API
// quitando el prefijo. Así no hay CORS ni preflight. API_PROXY_TARGET lo lee Node, no
// llega al navegador (no es VITE_*), y no es un secreto.
const apiTarget = process.env["API_PROXY_TARGET"] ?? "http://localhost:8000";

const proxy = {
  "/api": {
    target: apiTarget,
    changeOrigin: false,
    rewrite: (path: string) => path.replace(/^\/api/, ""),
  },
};

const BASE_HEADERS = {
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
};

// CSP estricta para el build (`npm run preview`). No se aplica en `npm run dev` porque el
// refresco en caliente de Vite inyecta scripts en línea.
const CSP = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self'",
  "connect-src 'self'",
  "img-src 'self' data:",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

export default defineConfig({
  plugins: [react()],
  // 127.0.0.1 explícito: "localhost" puede resolver a IPv6 (::1) y dejar al navegador o a
  // curl esperando en la dirección equivocada.
  server: { host: "127.0.0.1", port: 5173, strictPort: true, proxy, headers: BASE_HEADERS },
  preview: {
    host: "127.0.0.1",
    port: 4173,
    strictPort: true,
    proxy,
    headers: { ...BASE_HEADERS, "Content-Security-Policy": CSP, "X-Frame-Options": "DENY" },
  },
  build: { sourcemap: false },
  test: {
    environment: "jsdom",
    setupFiles: ["./tests/setup.ts"],
    include: ["tests/**/*.test.{ts,tsx}"],
    restoreMocks: true,
  },
});
