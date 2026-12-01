import type { TelegramDetail } from "../api/types";
import { TELEGRAM_LABEL } from "../lib/labels";

/**
 * Estado de Telegram en el detalle. Distingue la sincronización confirmada de la pendiente o
 * fallida (alcance.md:103). `last_error` solo llega con texto para el Administrador.
 */
export function TelegramStatus({ telegram }: { telegram: TelegramDetail }) {
  return (
    <div className={`telegram ${telegram.synced ? "tg-ok" : "tg-pending"}`}>
      <p>
        <strong>{TELEGRAM_LABEL[telegram.status]}</strong>
        {telegram.simulated ? (
          <span className="muted"> (simulado: no se envía al chat real)</span>
        ) : null}
      </p>
      {!telegram.synced ? (
        <p className="muted">El aviso de Telegram no refleja todavía el estado actual.</p>
      ) : null}
      {telegram.last_error ? (
        <p className="tg-error">
          <span className="muted">Último error: </span>
          {telegram.last_error}
        </p>
      ) : null}
    </div>
  );
}
