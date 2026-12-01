// Token de sesión: en memoria y en sessionStorage (por pestaña).
// - sessionStorage sobrevive a recargar la página, se borra al cerrar la pestaña y no se
//   comparte con otras pestañas.
// - No se usa el almacenamiento local persistente (quedaría en disco sin límite; una prueba lo
//   vigila en tests/units.test.ts) ni cookies (la API autentica con
//   la cabecera Authorization y CORS no admite credenciales).
// - Si el almacenamiento está bloqueado, la copia en memoria mantiene la sesión mientras la
//   página siga abierta.
// El riesgo que queda es XSS: React escapa todo el texto, no se inserta HTML crudo
// y el build se sirve con una CSP estricta (vite.config.ts).

const KEY = "mesa.session-token";

let memoryToken: string | null = null;

export function getToken(): string | null {
  if (memoryToken) return memoryToken;
  try {
    memoryToken = window.sessionStorage.getItem(KEY);
  } catch {
    memoryToken = null;
  }
  return memoryToken;
}

export function setToken(token: string): void {
  memoryToken = token;
  try {
    window.sessionStorage.setItem(KEY, token);
  } catch {
    // almacenamiento bloqueado: queda solo en memoria
  }
}

export function clearToken(): void {
  memoryToken = null;
  try {
    window.sessionStorage.removeItem(KEY);
  } catch {
    // nada que limpiar
  }
}
