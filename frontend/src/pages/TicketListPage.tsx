import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";

import { listMyTickets, listTickets } from "../api/endpoints";
import type { Status, TicketListItem, TicketPage } from "../api/types";
import { useCurrentUser } from "../auth/AuthContext";
import { PriorityBadge, StatusBadge, TelegramBadge } from "../components/Badges";
import { ErrorMessage } from "../components/ErrorMessage";
import { Loading } from "../components/Loading";
import { formatDateTime } from "../lib/dates";
import { errorMessage } from "../lib/errors";

type View = Status | "MIAS";

interface Tab {
  view: View;
  label: string;
  empty: string;
}

const TABS: Tab[] = [
  { view: "PENDIENTE", label: "Pendientes", empty: "No hay solicitudes pendientes." },
  { view: "EN_ATENCION", label: "En atención", empty: "No hay solicitudes en atención." },
  { view: "RESUELTA", label: "Resueltas", empty: "No hay solicitudes resueltas." },
  { view: "MIAS", label: "Mis solicitudes", empty: "No tienes solicitudes en atención." },
];

function fetchPage(view: View, cursor: string | null, signal?: AbortSignal): Promise<TicketPage> {
  return view === "MIAS" ? listMyTickets(cursor, signal) : listTickets(view, cursor, signal);
}

export function TicketListPage() {
  const user = useCurrentUser();
  const [params, setParams] = useSearchParams();
  // alcance.md:125: "Mis solicitudes" es un filtro del Agente; el Administrador no lo tiene.
  const tabs = TABS.filter((t) => t.view !== "MIAS" || user.role === "AGENTE");
  const requested = params.get("estado");
  const tab = tabs.find((t) => t.view === requested) ?? tabs[0]!;
  const view = tab.view;

  const [items, setItems] = useState<TicketListItem[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const moreController = useRef<AbortController | null>(null);

  // Primera página: al entrar, al cambiar de pestaña y al pulsar "Actualizar".
  useEffect(() => {
    const controller = new AbortController();
    moreController.current?.abort();
    setLoading(true);
    setLoadingMore(false);
    setError(null);
    fetchPage(view, null, controller.signal)
      .then((page) => {
        setItems(page.items);
        setNextCursor(page.next_cursor);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setItems([]);
        setNextCursor(null);
        setError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [view, reloadKey]);

  const loadMore = useCallback(() => {
    if (!nextCursor || loadingMore) return;
    const controller = new AbortController();
    moreController.current = controller;
    setLoadingMore(true);
    setError(null);
    fetchPage(view, nextCursor, controller.signal)
      .then((page) => {
        setItems((prev) => [...prev, ...page.items]);
        setNextCursor(page.next_cursor);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingMore(false);
      });
  }, [view, nextCursor, loadingMore]);

  return (
    <section aria-labelledby="list-title">
      <div className="toolbar">
        <h1 id="list-title">Solicitudes</h1>
        <div className="toolbar-actions">
          {user.role === "ADMIN" ? (
            <Link to="/solicitudes/nueva" className="button-link">
              Nueva solicitud
            </Link>
          ) : null}
          <button
            type="button"
            className="secondary"
            onClick={() => setReloadKey((k) => k + 1)}
            disabled={loading}
          >
            Actualizar
          </button>
        </div>
      </div>

      <nav aria-label="Filtrar por estado" className="tabs">
        {tabs.map((t) => (
          <button
            key={t.view}
            type="button"
            className="tab"
            aria-pressed={t.view === view}
            onClick={() => setParams({ estado: t.view })}
          >
            {t.label}
          </button>
        ))}
      </nav>

      {loading ? (
        <Loading text="Cargando solicitudes…" />
      ) : error && items.length === 0 ? (
        <ErrorMessage message={error} onRetry={() => setReloadKey((k) => k + 1)} />
      ) : items.length === 0 ? (
        <p className="empty">{tab.empty}</p>
      ) : (
        <>
          <table className="tickets">
            <caption className="sr-only">{tab.label}</caption>
            <thead>
              <tr>
                <th scope="col">#</th>
                <th scope="col">Empresa</th>
                <th scope="col">Título</th>
                <th scope="col">Prioridad</th>
                <th scope="col">Estado</th>
                <th scope="col">Responsable</th>
                <th scope="col">Creada</th>
                <th scope="col">Telegram</th>
              </tr>
            </thead>
            <tbody>
              {items.map((t) => (
                <tr key={t.id}>
                  <td data-label="#" className="nowrap">{t.id}</td>
                  <td data-label="Empresa">{t.client_company.name}</td>
                  <td data-label="Título" className="title-cell">
                    <Link to={`/solicitudes/${t.id}`}>{t.title}</Link>
                  </td>
                  <td data-label="Prioridad">
                    <PriorityBadge priority={t.priority} />
                  </td>
                  <td data-label="Estado">
                    <StatusBadge status={t.status} />
                  </td>
                  <td data-label="Responsable">{t.assignee?.full_name ?? "—"}</td>
                  <td data-label="Creada">
                    <time dateTime={t.created_at}>{formatDateTime(t.created_at)}</time>
                  </td>
                  <td data-label="Telegram">
                    <TelegramBadge telegram={t.telegram} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {error ? <ErrorMessage message={error} /> : null}
          {nextCursor ? (
            <button type="button" onClick={loadMore} disabled={loadingMore} aria-busy={loadingMore}>
              {loadingMore ? "Cargando…" : "Cargar más"}
            </button>
          ) : null}
        </>
      )}
    </section>
  );
}
