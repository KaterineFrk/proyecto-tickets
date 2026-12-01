import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useParams } from "react-router";

import { ApiError } from "../api/client";
import type { ApiResult } from "../api/client";
import { addNote, getTicket, resolveTicket, retryTelegram, takeTicket } from "../api/endpoints";
import type { Actor, TicketDetail, User } from "../api/types";
import { useCurrentUser } from "../auth/AuthContext";
import { PriorityBadge, StatusBadge } from "../components/Badges";
import { ErrorMessage } from "../components/ErrorMessage";
import { Loading } from "../components/Loading";
import { TelegramStatus } from "../components/TelegramStatus";
import { TextActionForm } from "../components/TextActionForm";
import { formatDateTime } from "../lib/dates";
import { MSG_NOT_FOUND, errorMessage } from "../lib/errors";
import { EVENT_LABEL, ORIGIN_LABEL } from "../lib/labels";
import { LIMITS } from "../lib/text";
import { useSubmit } from "../lib/useSubmit";

// Mismo rango que la API (entero positivo de hasta 19 dígitos); otra cosa ni se consulta.
const ID_PATTERN = /^[1-9][0-9]{0,18}$/;

type Feedback = { kind: "ok" | "error"; text: string } | null;

function actorText(actor: Actor): string {
  return actor.kind === "CREDENCIAL" ? `${actor.name} (integración)` : actor.name;
}

function DateValue({ iso }: { iso: string | null }) {
  return iso ? <time dateTime={iso}>{formatDateTime(iso)}</time> : <>—</>;
}

/**
 * Qué acciones se ofrecen. Es solo comodidad: la API valida rol, responsable y estado
 * (alcance.md:52) y responde 403/409 si alguien llama directamente.
 */
export function allowedActions(ticket: TicketDetail, user: User) {
  const isAgent = user.role === "AGENTE";
  const isAssignee = isAgent && ticket.status === "EN_ATENCION" && ticket.assignee?.id === user.id;
  return {
    take: isAgent && ticket.status === "PENDIENTE",
    note: isAssignee,
    resolve: isAssignee,
    retryTelegram: user.role === "ADMIN" && !ticket.telegram.synced,
  };
}

function flashFrom(state: unknown): string | null {
  const flash = typeof state === "object" && state !== null ? (state as { flash?: unknown }).flash : null;
  return typeof flash === "string" ? flash : null;
}

export function TicketDetailPage() {
  const user = useCurrentUser();
  const location = useLocation();
  const { id = "" } = useParams();
  const validId = ID_PATTERN.test(id);
  const [ticket, setTicket] = useState<TicketDetail | null>(null);
  const [error, setError] = useState<string | null>(validId ? null : MSG_NOT_FOUND);
  const [loading, setLoading] = useState(validId);
  const [reloadKey, setReloadKey] = useState(0);
  const [feedback, setFeedback] = useState<Feedback>(() => {
    const flash = flashFrom(location.state);
    return flash ? { kind: "ok", text: flash } : null;
  });
  // Un solo candado para todas las acciones de la solicitud: mientras una se envía, las demás
  // quedan desactivadas (alcance.md:81, :83).
  const { busy, run } = useSubmit();

  useEffect(() => {
    if (!validId) {
      setTicket(null);
      setError(MSG_NOT_FOUND);
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    getTicket(id, controller.signal)
      .then(setTicket)
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setTicket(null);
        setError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [id, validId, reloadKey]);

  /** Recarga sin ocultar la pantalla (tras un 409, para mostrar el estado real). */
  const refreshQuietly = useCallback(async () => {
    try {
      setTicket(await getTicket(id));
    } catch {
      // Se conserva lo que había; el mensaje del 409 ya explica qué pasó.
    }
  }, [id]);

  /**
   * Ejecuta una acción con el candado común. Si la API responde, reemplaza el detalle con el
   * PanelTicketDetail que devuelve. Los errores se muestran en el aviso de la página (un 409
   * además recarga el detalle, y el formulario puede desaparecer), salvo los del campo de
   * texto (422 y 413), que se relanzan para que el formulario los muestre bajo el campo.
   * Devuelve true solo si la acción se completó.
   */
  const perform = useCallback(
    async (
      action: () => Promise<ApiResult<TicketDetail>>,
      okText: (result: ApiResult<TicketDetail>) => string,
    ): Promise<boolean> => {
      const done = await run(async () => {
        setFeedback(null);
        try {
          const result = await action();
          setTicket(result.data);
          setFeedback({ kind: "ok", text: okText(result) });
          return true;
        } catch (err) {
          if (err instanceof ApiError && (err.status === 422 || err.status === 413)) throw err;
          if (err instanceof ApiError && err.status === 409) await refreshQuietly();
          setFeedback({ kind: "error", text: errorMessage(err) });
          return false;
        }
      });
      return done === true;
    },
    [run, refreshQuietly],
  );

  /** Acciones de un solo botón (no tienen campos: cualquier error va al aviso). */
  const performButton = useCallback(
    (action: () => Promise<ApiResult<TicketDetail>>, okText: (r: ApiResult<TicketDetail>) => string) => {
      perform(action, okText).catch((err: unknown) => setFeedback({ kind: "error", text: errorMessage(err) }));
    },
    [perform],
  );

  // El aviso queda arriba: se lleva a la vista para que se vea aunque se actuó desde abajo.
  const feedbackRef = useRef<HTMLParagraphElement | null>(null);
  useEffect(() => {
    if (feedback) feedbackRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [feedback]);

  const back = (
    <p>
      <Link to="/solicitudes">← Volver al listado</Link>
    </p>
  );

  if (loading) return <Loading text="Cargando la solicitud…" />;
  if (error || !ticket) {
    return (
      <>
        {back}
        <ErrorMessage
          message={error ?? MSG_NOT_FOUND}
          {...(error !== MSG_NOT_FOUND ? { onRetry: () => setReloadKey((k) => k + 1) } : {})}
        />
      </>
    );
  }

  const can = allowedActions(ticket, user);
  const ticketId = ticket.id;

  return (
    <article aria-labelledby="ticket-title">
      {back}
      <div className="toolbar">
        <h1 id="ticket-title">
          <span className="muted">#{ticket.id}</span> <span className="user-text">{ticket.title}</span>
        </h1>
        <button type="button" className="secondary" onClick={() => setReloadKey((k) => k + 1)} disabled={busy}>
          Actualizar
        </button>
      </div>

      {feedback ? (
        <p
          ref={feedbackRef}
          className={feedback.kind === "ok" ? "success" : "error-box-inline"}
          role={feedback.kind === "ok" ? "status" : "alert"}>
          {feedback.text}
        </p>
      ) : null}

      {can.take ? (
        <div className="actions">
          <button
            type="button"
            disabled={busy}
            aria-busy={busy}
            onClick={() =>
              performButton(
                () => takeTicket(ticketId),
                (r) => (r.replayed ? "Ya tenías asignada esta solicitud." : "Tomaste la solicitud."),
              )
            }
          >
            {busy ? "Enviando…" : "Tomar"}
          </button>
        </div>
      ) : null}

      <dl className="fields">
        <dt>Empresa cliente</dt>
        <dd>{ticket.client_company.name}</dd>
        <dt>Estado</dt>
        <dd>
          <StatusBadge status={ticket.status} />
        </dd>
        <dt>Prioridad</dt>
        <dd>
          <PriorityBadge priority={ticket.priority} />
        </dd>
        <dt>Responsable</dt>
        <dd>{ticket.assignee?.full_name ?? "Sin responsable"}</dd>
        <dt>Origen</dt>
        <dd>
          {ORIGIN_LABEL[ticket.origin.type]} · {actorText(ticket.origin.creator)}
        </dd>
        <dt>Referencia externa</dt>
        <dd className="user-text">{ticket.external_reference ?? "—"}</dd>
        <dt>Creada</dt>
        <dd>
          <DateValue iso={ticket.created_at} />
        </dd>
        <dt>Tomada</dt>
        <dd>
          <DateValue iso={ticket.taken_at} />
        </dd>
        <dt>Resuelta</dt>
        <dd>
          <DateValue iso={ticket.resolved_at} />
        </dd>
      </dl>

      <section aria-labelledby="desc-title">
        <h2 id="desc-title">Descripción</h2>
        <p className="user-text">{ticket.description}</p>
      </section>

      {ticket.resolution_comment !== null ? (
        <section aria-labelledby="resolution-title">
          <h2 id="resolution-title">Resolución</h2>
          <p className="user-text">{ticket.resolution_comment}</p>
        </section>
      ) : null}

      <section aria-labelledby="telegram-title">
        <h2 id="telegram-title">Telegram</h2>
        <TelegramStatus telegram={ticket.telegram} />
        {can.retryTelegram ? (
          <button
            type="button"
            className="spaced"
            disabled={busy}
            aria-busy={busy}
            onClick={() =>
              performButton(
                () => retryTelegram(ticketId),
                (r) =>
                  r.data.telegram.synced
                    ? "Telegram quedó sincronizado."
                    : "Telegram volvió a fallar. Revisa el último error y reintenta más tarde.",
              )
            }
          >
            {busy ? "Enviando…" : "Reintentar sincronización"}
          </button>
        ) : null}
      </section>

      {can.note ? (
        <section aria-labelledby="note-title">
          <h2 id="note-title">Agregar nota de avance</h2>
          <TextActionForm
            id="note"
            label="Nota"
            apiField="body"
            max={LIMITS.note}
            submitLabel="Agregar nota"
            busyLabel="Enviando…"
            busy={busy}
            onSubmit={(text) => perform(() => addNote(ticketId, text), () => "Nota agregada.")}
          />
        </section>
      ) : null}

      {can.resolve ? (
        <section aria-labelledby="resolve-title">
          <h2 id="resolve-title">Resolver</h2>
          <TextActionForm
            id="resolution"
            label="Comentario de resolución"
            apiField="comment"
            max={LIMITS.resolution}
            submitLabel="Resolver solicitud"
            busyLabel="Enviando…"
            busy={busy}
            confirmText={`¿Resolver la solicitud #${ticketId}? Después no se puede reabrir ni cambiar el comentario.`}
            onSubmit={(text) =>
              perform(
                () => resolveTicket(ticketId, text),
                (r) =>
                  r.replayed
                    ? "La solicitud ya estaba resuelta con ese mismo comentario."
                    : "Solicitud resuelta.",
              )
            }
          />
        </section>
      ) : null}

      <section aria-labelledby="history-title">
        <h2 id="history-title">Historial</h2>
        <ol className="history">
          {ticket.history.map((event, index) => (
            <li key={`${event.created_at}-${index}`}>
              <div>
                <strong>{EVENT_LABEL[event.type]}</strong> · {actorText(event.actor)} ·{" "}
                <time dateTime={event.created_at}>{formatDateTime(event.created_at)}</time>
              </div>
              {event.body !== null ? <p className="user-text">{event.body}</p> : null}
            </li>
          ))}
        </ol>
      </section>
    </article>
  );
}
