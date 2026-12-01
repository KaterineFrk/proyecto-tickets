import type { EventType, Priority, Role, Status, TelegramSyncStatus } from "../api/types";

export const ROLE_LABEL: Record<Role, string> = { ADMIN: "Administrador", AGENTE: "Agente" };

export const STATUS_LABEL: Record<Status, string> = {
  PENDIENTE: "Pendiente",
  EN_ATENCION: "En atención",
  RESUELTA: "Resuelta",
};

export const PRIORITY_LABEL: Record<Priority, string> = {
  ALTA: "Alta",
  NORMAL: "Normal",
  BAJA: "Baja",
};

export const EVENT_LABEL: Record<EventType, string> = {
  CREACION: "Creación",
  TOMA: "Toma",
  NOTA: "Nota",
  RESOLUCION: "Resolución",
};

export const TELEGRAM_LABEL: Record<TelegramSyncStatus, string> = {
  SINCRONIZADO: "Sincronizado",
  PENDIENTE: "Pendiente de sincronizar",
  ENVIANDO: "Enviando…",
  FALLIDO: "Falló la sincronización",
};

export const ORIGIN_LABEL = { USUARIO: "Usuario", INTEGRACION: "Integración" } as const;
