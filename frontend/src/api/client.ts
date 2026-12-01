// Cliente HTTP mínimo sobre fetch. Todas las rutas pasan por el proxy de Vite (/api → API),
// así que el navegador nunca hace peticiones de otro origen (sin CORS).
//
// Seguridad: nunca se registran cabeceras, tokens ni cuerpos de respuesta.

import { getToken } from "../auth/session";

const API_BASE = "/api";

export interface ErrorDetail {
  campo: string;
  mensaje: string;
}

/** Error de la API con el formato {"error": {code, message, details?, data?}}. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: ErrorDetail[];
  readonly data: Record<string, unknown> | null;
  /** Segundos de la cabecera Retry-After (429), si vino. */
  readonly retryAfter: number | null;

  constructor(
    status: number,
    code: string,
    message: string,
    options: {
      details?: ErrorDetail[];
      data?: Record<string, unknown> | null;
      retryAfter?: number | null;
    } = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = options.details ?? [];
    this.data = options.data ?? null;
    this.retryAfter = options.retryAfter ?? null;
  }
}

/** status 0: no hubo respuesta (red caída, proxy sin API, petición abortada). */
export const NETWORK_ERROR_STATUS = 0;

type UnauthorizedHandler = () => void;
let unauthorizedHandler: UnauthorizedHandler | null = null;

/** El AuthProvider registra aquí qué hacer ante un 401 de una petición con sesión. */
export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

export interface RequestOptions {
  method?: "GET" | "POST";
  body?: unknown;
  query?: Record<string, string | number | null | undefined>;
  signal?: AbortSignal;
  /** false en /auth/login: no se envía token ni se trata el 401 como sesión vencida. */
  auth?: boolean;
}

function buildUrl(path: string, query: RequestOptions["query"]): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  }
  const qs = params.toString();
  return `${API_BASE}${path}${qs ? `?${qs}` : ""}`;
}

function parseRetryAfter(value: string | null): number | null {
  if (value === null || !/^\d+$/.test(value.trim())) return null;
  return Number(value.trim());
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function toApiError(status: number, body: unknown, retryAfter: number | null): ApiError {
  const error = isRecord(body) && isRecord(body["error"]) ? body["error"] : null;
  const code = error && typeof error["code"] === "string" ? error["code"] : `http_${status}`;
  const message =
    error && typeof error["message"] === "string" ? error["message"] : "Error en la solicitud.";
  const details: ErrorDetail[] = [];
  if (error && Array.isArray(error["details"])) {
    for (const item of error["details"]) {
      if (isRecord(item) && typeof item["campo"] === "string" && typeof item["mensaje"] === "string") {
        details.push({ campo: item["campo"], mensaje: item["mensaje"] });
      }
    }
  }
  const data = error && isRecord(error["data"]) ? error["data"] : null;
  return new ApiError(status, code, message, { details, data, retryAfter });
}

export interface ApiResult<T> {
  data: T;
  /** true si la API respondió con `Idempotent-Replayed: true` (la acción ya estaba hecha). */
  replayed: boolean;
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  return (await apiRequestWithMeta<T>(path, options)).data;
}

export async function apiRequestWithMeta<T>(
  path: string,
  options: RequestOptions = {},
): Promise<ApiResult<T>> {
  const { method = "GET", body, query, signal, auth = true } = options;
  const headers: Record<string, string> = { Accept: "application/json" };
  const token = auth ? getToken() : null;
  if (token) headers["Authorization"] = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";

  const init: RequestInit = { method, headers, cache: "no-store", credentials: "omit" };
  if (body !== undefined) init.body = JSON.stringify(body);
  if (signal) init.signal = signal;

  let response: Response;
  try {
    response = await fetch(buildUrl(path, query), init);
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ApiError(NETWORK_ERROR_STATUS, "red", "No se pudo contactar al servidor.");
  }

  const replayed = response.headers.get("Idempotent-Replayed") === "true";
  if (response.status === 204) return { data: undefined as T, replayed };

  let parsed: unknown = null;
  const text = await response.text();
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null; // p. ej. una página de error del proxy: se trata como error genérico
    }
  }

  if (!response.ok) {
    const error = toApiError(
      response.status,
      parsed,
      parseRetryAfter(response.headers.get("Retry-After")),
    );
    if (response.status === 401 && token && unauthorizedHandler) unauthorizedHandler();
    throw error;
  }
  return { data: parsed as T, replayed };
}
