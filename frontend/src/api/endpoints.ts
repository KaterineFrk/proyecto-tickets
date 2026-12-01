import { apiRequest, apiRequestWithMeta } from "./client";
import type { ApiResult } from "./client";
import type { Company, LoginResponse, Priority, Status, TicketDetail, TicketPage, User } from "./types";

export const PAGE_SIZE = 20;

export function login(email: string, password: string): Promise<LoginResponse> {
  return apiRequest<LoginResponse>("/auth/login", {
    method: "POST",
    body: { email, password },
    auth: false,
  });
}

export function logout(): Promise<void> {
  return apiRequest<void>("/auth/logout", { method: "POST" });
}

export function fetchMe(signal?: AbortSignal): Promise<User> {
  return apiRequest<User>("/auth/me", signal ? { signal } : {});
}

export function listTickets(
  estado: Status,
  cursor: string | null,
  signal?: AbortSignal,
): Promise<TicketPage> {
  return apiRequest<TicketPage>("/tickets", {
    query: { estado, limit: PAGE_SIZE, cursor },
    ...(signal ? { signal } : {}),
  });
}

export function listMyTickets(cursor: string | null, signal?: AbortSignal): Promise<TicketPage> {
  return apiRequest<TicketPage>("/tickets/mias", {
    query: { limit: PAGE_SIZE, cursor },
    ...(signal ? { signal } : {}),
  });
}

export function getTicket(id: string, signal?: AbortSignal): Promise<TicketDetail> {
  return apiRequest<TicketDetail>(`/tickets/${encodeURIComponent(id)}`, signal ? { signal } : {});
}

// ------------------------------------------------------------------ acciones y creación

export function takeTicket(id: number): Promise<ApiResult<TicketDetail>> {
  return apiRequestWithMeta<TicketDetail>(`/tickets/${id}/tomar`, { method: "POST" });
}

export function addNote(id: number, body: string): Promise<ApiResult<TicketDetail>> {
  return apiRequestWithMeta<TicketDetail>(`/tickets/${id}/notas`, { method: "POST", body: { body } });
}

export function resolveTicket(id: number, comment: string): Promise<ApiResult<TicketDetail>> {
  return apiRequestWithMeta<TicketDetail>(`/tickets/${id}/resolver`, {
    method: "POST",
    body: { comment },
  });
}

export function retryTelegram(id: number): Promise<ApiResult<TicketDetail>> {
  return apiRequestWithMeta<TicketDetail>(`/tickets/${id}/telegram/reintentar`, { method: "POST" });
}

export function listCompanies(signal?: AbortSignal): Promise<Company[]> {
  return apiRequest<Company[]>("/empresas", signal ? { signal } : {});
}

export interface TicketCreate {
  client_company_id: number;
  title: string;
  description: string;
  priority: Priority;
  external_reference: string | null;
}

export function createTicket(payload: TicketCreate): Promise<TicketDetail> {
  return apiRequest<TicketDetail>("/tickets", { method: "POST", body: payload });
}
