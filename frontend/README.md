# Panel web (React + TypeScript + Vite)

Requisitos: Node 22.13 o superior dentro de la serie 22 (probado con 22.21.0) y npm 10. La API
debe estar corriendo en `http://localhost:8000` (`docker compose up -d api`).

```bash
cd frontend
npm ci            # instala exactamente lo del package-lock.json
npm run dev       # http://127.0.0.1:5173
```

| Comando | Qué hace |
| --- | --- |
| `npm run dev` | Servidor de desarrollo con recarga en caliente (sin CSP, ver abajo) |
| `npm test -- --run` | Pruebas (Vitest + Testing Library, sin red ni backend) |
| `npm run typecheck` | TypeScript estricto sobre la app, las pruebas y `vite.config.ts` |
| `npm run build` | Typecheck + build de producción en `dist/` |
| `npm run preview` | Sirve `dist/` en http://127.0.0.1:4173 con CSP estricta |

## Cómo habla con la API (sin CORS)

El navegador solo habla con el origen del panel. Vite reenvía `/api/*` a la API quitando el
prefijo (`/api/tickets` → `http://localhost:8000/tickets`), en `dev` y en `preview`. Otro destino:
`API_PROXY_TARGET=http://otra-maquina:8000 npm run dev` (la lee Node; no llega al navegador).

Los servidores escuchan en `127.0.0.1` (no en `localhost`), para no depender de IPv6: en
Windows `localhost` puede resolver a `::1` y quedarse esperando.

Limitación local: detrás del proxy todas las peticiones llegan desde la misma IP, así que el
límite de intentos de login por IP es compartido.

## Seguridad

- **Token de sesión en `sessionStorage`** (por pestaña): sobrevive a recargar, se borra al
  cerrar la pestaña y no se comparte entre pestañas. Sin cookies: la API autentica con
  `Authorization: Bearer`. Cerrar sesión revoca el token en la API y lo borra aunque la API no
  responda. Un 401 en cualquier pantalla borra la sesión y vuelve al login.
- **Texto plano**: React escapa todo; no se usa `dangerouslySetInnerHTML`, `innerHTML`, `eval`,
  `console.*` ni variables `VITE_*` (una prueba lo verifica en `tests/units.test.ts`).
- **CSP** en `npm run preview`: `default-src 'self'; script-src 'self'; style-src 'self';
  connect-src 'self'; …; frame-ancestors 'none'`. En `npm run dev` no se aplica porque la recarga
  en caliente de Vite inyecta scripts en línea.

## Notas de instalación

- Versiones exactas (`.npmrc` con `save-exact=true`). Se eligieron versiones con al menos dos
  semanas publicadas y compatibles con Node 22.21 (react-router 8 y jsdom 30+ exigen Node ≥ 22.22).
- El `package-lock.json` se generó con `npm install --legacy-peer-deps` por un fallo de
  npm 10.9.4 con vitest ("Cannot read properties of null (reading 'edgesOut')" al resolver sus
  dependencias peer opcionales). Todas las peer necesarias están declaradas explícitamente, y
  **`npm ci` normal funciona** desde el lockfile. Solo para agregar o cambiar dependencias hay
  que repetir `npm install --legacy-peer-deps`.
- **PowerShell**: si `npm` falla con "la ejecución de scripts está deshabilitada" (npm.ps1
  bloqueado por la política de ejecución), usa `npm.cmd` en su lugar: `npm.cmd ci`,
  `npm.cmd run dev`, `npm.cmd test -- --run`.
- **Windows**: ejecuta las pruebas desde una terminal cuya ruta empiece con `C:\` en mayúscula
  (PowerShell lo hace por defecto). Con `c:\` en minúscula Vitest carga dos veces su archivo de
  preparación y responde "Vitest failed to find the current suite".
