// Espejo de los esquemas de la API (backend/app/auth/schemas.py y backend/app/tickets/schemas.py).
// Si cambia un esquema del backend, este archivo debe cambiar con él.

export type Role = "ADMIN" | "AGENTE";
export type Status = "PENDIENTE" | "EN_ATENCION" | "RESUELTA";
export type Priority = "ALTA" | "NORMAL" | "BAJA";
export type TelegramSyncStatus = "PENDIENTE" | "ENVIANDO" | "SINCRONIZADO" | "FALLIDO";
export type EventType = "CREACION" | "TOMA" | "NOTA" | "RESOLUCION";

export interface Organization {
  id: number;
  name: string;
}

export interface User {
  id: number;
  email: string;
  full_name: string;
  role: Role;
  organization: Organization;
}

export interface LoginResponse {
  token: string;
  token_type: "bearer";
  expires_at: string;
  user: User;
}

export interface Company {
  id: number;
  name: string;
}

export interface Person {
  id: number;
  full_name: string;
}

export interface Actor {
  kind: "USUARIO" | "CREDENCIAL";
  id: number;
  name: string;
}

export interface Origin {
  type: "USUARIO" | "INTEGRACION";
  creator: Actor;
}

export interface TelegramSummary {
  status: TelegramSyncStatus;
  synced: boolean;
}

export interface TelegramDetail extends TelegramSummary {
  simulated: boolean;
  /** Solo viene con texto para el Administrador; la API lo deja en null para el Agente. */
  last_error: string | null;
}

export interface TicketEvent {
  type: EventType;
  actor: Actor;
  body: string | null;
  created_at: string;
}

export interface TicketListItem {
  id: number;
  client_company: Company;
  title: string;
  priority: Priority;
  status: Status;
  assignee: Person | null;
  created_at: string;
  telegram: TelegramSummary;
}

export interface TicketPage {
  items: TicketListItem[];
  next_cursor: string | null;
}

export interface TicketDetail {
  id: number;
  client_company: Company;
  title: string;
  description: string;
  priority: Priority;
  status: Status;
  external_reference: string | null;
  origin: Origin;
  assignee: Person | null;
  created_at: string;
  taken_at: string | null;
  resolved_at: string | null;
  resolution_comment: string | null;
  history: TicketEvent[];
  telegram: TelegramDetail;
}
