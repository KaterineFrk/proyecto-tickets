// Doble de fetch para las pruebas: sin red ni backend. Cada ruta "MÉTODO /ruta" responde lo
// configurado; se registran las llamadas para comprobar qué se envió.

import { vi } from "vitest";

import type { TicketDetail, TicketListItem, User } from "../src/api/types";

export interface FakeResponse {
  status?: number;
  body?: unknown;
  headers?: Record<string, string>;
}

type Handler = FakeResponse | ((call: Call) => FakeResponse | Promise<FakeResponse>) | "network-error";

export interface Call {
  method: string;
  path: string;
  query: URLSearchParams;
  headers: Record<string, string>;
  body: unknown;
}

export interface FakeApi {
  calls: Call[];
  on: (route: string, handler: Handler) => void;
  callsTo: (route: string) => Call[];
}

export function installFakeApi(routes: Record<string, Handler> = {}): FakeApi {
  const table = new Map<string, Handler>(Object.entries(routes));
  const calls: Call[] = [];

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = (init?.method ?? "GET").toUpperCase();
    const path = url.pathname.replace(/^\/api/, "");
    const headers = { ...((init?.headers as Record<string, string> | undefined) ?? {}) };
    const body = typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : undefined;
    const call: Call = { method, path, query: url.searchParams, headers, body };
    calls.push(call);

    const handler = table.get(`${method} ${path}`);
    if (handler === undefined) {
      return new Response(JSON.stringify({ error: { code: "no_encontrado", message: "x" } }), {
        status: 404,
      });
    }
    if (handler === "network-error") throw new TypeError("Failed to fetch");
    const result = typeof handler === "function" ? await handler(call) : handler;
    const status = result.status ?? 200;
    const text = result.body === undefined ? null : JSON.stringify(result.body);
    return new Response(status === 204 ? null : text, { status, headers: result.headers ?? {} });
  });

  vi.stubGlobal("fetch", fetchMock);
  return {
    calls,
    on: (route, handler) => table.set(route, handler),
    callsTo: (route) => calls.filter((c) => `${c.method} ${c.path}` === route),
  };
}

export function apiError(status: number, code: string, extra: Record<string, unknown> = {}): FakeResponse {
  return { status, body: { error: { code, message: "mensaje del servidor", ...extra } } };
}

// ------------------------------------------------------------------- datos de ejemplo

export const ADMIN: User = {
  id: 1,
  email: "carla@nexo.test",
  full_name: "Carla Méndez",
  role: "ADMIN",
  organization: { id: 1, name: "Nexo" },
};

export const AGENT: User = {
  id: 2,
  email: "ana@nexo.test",
  full_name: "Ana Torres",
  role: "AGENTE",
  organization: { id: 1, name: "Nexo" },
};

export function listItem(id: number, overrides: Partial<TicketListItem> = {}): TicketListItem {
  return {
    id,
    client_company: { id: 10, name: "Comercial Aurora" },
    title: `Solicitud ${id}`,
    priority: "ALTA",
    status: "PENDIENTE",
    assignee: null,
    created_at: "2026-11-20T15:00:00Z",
    telegram: { status: "SINCRONIZADO", synced: true },
    ...overrides,
  };
}

export function detail(overrides: Partial<TicketDetail> = {}): TicketDetail {
  return {
    id: 7,
    client_company: { id: 10, name: "Comercial Aurora" },
    title: "No imprime etiquetas",
    description: "La impresora de la bodega no responde.",
    priority: "ALTA",
    status: "EN_ATENCION",
    external_reference: "ERP-123",
    origin: { type: "USUARIO", creator: { kind: "USUARIO", id: 1, name: "Carla Méndez" } },
    assignee: { id: 2, full_name: "Ana Torres" },
    created_at: "2026-11-20T15:00:00Z",
    taken_at: "2026-11-20T15:05:00Z",
    resolved_at: null,
    resolution_comment: null,
    history: [
      { type: "CREACION", actor: { kind: "USUARIO", id: 1, name: "Carla Méndez" }, body: null, created_at: "2026-11-20T15:00:00Z" },
      { type: "TOMA", actor: { kind: "USUARIO", id: 2, name: "Ana Torres" }, body: null, created_at: "2026-11-20T15:05:00Z" },
      { type: "NOTA", actor: { kind: "USUARIO", id: 2, name: "Ana Torres" }, body: "Revisando el cable.", created_at: "2026-11-20T15:10:00Z" },
    ],
    telegram: { status: "SINCRONIZADO", synced: true, simulated: false, last_error: null },
    ...overrides,
  };
}
