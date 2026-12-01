import type { Priority, Status, TelegramSummary } from "../api/types";
import { PRIORITY_LABEL, STATUS_LABEL } from "../lib/labels";

export function StatusBadge({ status }: { status: Status }) {
  return <span className={`badge status-${status.toLowerCase()}`}>{STATUS_LABEL[status]}</span>;
}

export function PriorityBadge({ priority }: { priority: Priority }) {
  return (
    <span className={`badge priority-${priority.toLowerCase()}`}>{PRIORITY_LABEL[priority]}</span>
  );
}

/** Indicador corto para el listado: sincronizado o falta sincronizar (alcance.md:103). */
export function TelegramBadge({ telegram }: { telegram: TelegramSummary }) {
  return telegram.synced ? (
    <span className="badge tg-ok">Telegram ✓</span>
  ) : (
    <span className="badge tg-pending">Falta sincronizar</span>
  );
}
