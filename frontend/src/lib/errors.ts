// Traduce los errores de la API a mensajes en español para la interfaz. Nunca muestra trazas,
// textos internos ni datos que la API no haya decidido exponer.

import { ApiError, NETWORK_ERROR_STATUS } from "../api/client";

export const MSG_SESSION_EXPIRED = "Tu sesión expiró o se cerró. Inicia sesión de nuevo.";
export const MSG_BAD_CREDENTIALS = "Correo o contraseña incorrectos.";
export const MSG_FORBIDDEN = "No tienes permiso para esta acción.";
export const MSG_NOT_FOUND = "La solicitud no existe o no tienes acceso a ella.";
export const MSG_UNAVAILABLE = "El servicio no está disponible. Intenta de nuevo en unos segundos.";
export const MSG_UNEXPECTED = "Ocurrió un error inesperado. Intenta de nuevo.";
export const MSG_INVALID = "Revisa los datos del formulario.";
export const MSG_TOO_LARGE = "El texto es demasiado largo.";

// 409 del panel (backend/app/tickets/domain.py).
const CONFLICT_MESSAGES: Record<string, string> = {
  ya_resuelta: "La solicitud ya está resuelta.",
  no_admite_notas: "La solicitud ya está resuelta: no admite más notas.",
  resolucion_distinta: "La solicitud ya se resolvió con otro comentario; se conserva el original.",
  sincronizacion_en_curso: "Otro Administrador está sincronizando con Telegram. Actualiza en unos segundos.",
};

export function waitText(seconds: number | null): string {
  if (seconds === null) return "en unos minutos";
  if (seconds < 60) return `en ${seconds} s`;
  return `en ${Math.ceil(seconds / 60)} min`;
}

function assigneeName(data: Record<string, unknown> | null): string | null {
  const assignee = data?.["assignee"];
  if (typeof assignee === "object" && assignee !== null && "full_name" in assignee) {
    const name = (assignee as { full_name: unknown }).full_name;
    return typeof name === "string" ? name : null;
  }
  return null;
}

export type ErrorContext = "login" | "general";

/** Mensaje visible para cualquier error (de la API, de red o inesperado). */
export function errorMessage(error: unknown, context: ErrorContext = "general"): string {
  if (!(error instanceof ApiError)) return MSG_UNEXPECTED;

  switch (error.status) {
    case NETWORK_ERROR_STATUS:
    case 502:
    case 503:
    case 504:
      return MSG_UNAVAILABLE;
    case 401:
      return context === "login" ? MSG_BAD_CREDENTIALS : MSG_SESSION_EXPIRED;
    case 403:
      return MSG_FORBIDDEN;
    case 404:
      return MSG_NOT_FOUND;
    case 409: {
      if (error.code === "ya_tomada") {
        const name = assigneeName(error.data);
        return name ? `Ya la tomó ${name}.` : "Otro agente ya tomó la solicitud.";
      }
      return CONFLICT_MESSAGES[error.code] ?? "La acción no es compatible con el estado actual.";
    }
    case 413:
      return MSG_TOO_LARGE;
    case 422:
      return context === "login" ? "Escribe un correo válido y tu contraseña." : MSG_INVALID;
    case 429:
      return context === "login"
        ? `Demasiados intentos. Intenta de nuevo ${waitText(error.retryAfter)}.`
        : `Demasiadas peticiones. Intenta de nuevo ${waitText(error.retryAfter)}.`;
    default:
      return MSG_UNEXPECTED;
  }
}
