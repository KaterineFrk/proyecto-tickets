// Recorrido continuo del Agente en la interfaz (HU-04, HU-06, HU-07), con un doble de la API
// que guarda estado: lo que hace una pantalla se ve en la siguiente.

import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { TicketDetail, TicketListItem } from "../src/api/types";
import { AGENT, detail, installFakeApi } from "./fakeApi";
import { renderApp } from "./render";

function toListItem(t: TicketDetail): TicketListItem {
  return {
    id: t.id,
    client_company: t.client_company,
    title: t.title,
    priority: t.priority,
    status: t.status,
    assignee: t.assignee,
    created_at: t.created_at,
    telegram: { status: t.telegram.status, synced: t.telegram.synced },
  };
}

describe("flujo del agente de principio a fin", () => {
  it("login → Pendientes → detalle → tomar → nota → resolver → Resueltas → cerrar sesión", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const ana = { kind: "USUARIO" as const, id: AGENT.id, name: AGENT.full_name };
    let ticket = detail({
      id: 12, title: "Lector de códigos", status: "PENDIENTE", assignee: null, taken_at: null,
      history: [{ type: "CREACION", actor: { kind: "USUARIO", id: 1, name: "Carla Méndez" }, body: null, created_at: "2026-11-20T15:00:00Z" }],
    });
    let token: string | null = null;
    const page = (items: TicketDetail[]) => ({ body: { items: items.map(toListItem), next_cursor: null } });

    const api = installFakeApi({
      "POST /auth/login": () => {
        token = "tok-ana";
        return { body: { token, token_type: "bearer", expires_at: "2026-11-21T00:00:00Z", user: AGENT } };
      },
      "POST /auth/logout": () => {
        token = null;
        return { status: 204 };
      },
      "GET /tickets": (call) => page([ticket].filter((t) => t.status === (call.query.get("estado") ?? "PENDIENTE"))),
      "GET /tickets/mias": () => page([ticket].filter((t) => t.status === "EN_ATENCION" && t.assignee?.id === AGENT.id)),
      "GET /tickets/12": () => ({ body: ticket }),
      "POST /tickets/12/tomar": () => {
        ticket = { ...ticket, status: "EN_ATENCION", assignee: { id: AGENT.id, full_name: AGENT.full_name }, taken_at: "2026-11-20T15:05:00Z",
          history: [...ticket.history, { type: "TOMA", actor: ana, body: null, created_at: "2026-11-20T15:05:00Z" }] };
        return { body: ticket };
      },
      "POST /tickets/12/notas": (call) => {
        const body = (call.body as { body: string }).body;
        ticket = { ...ticket, history: [...ticket.history, { type: "NOTA", actor: ana, body, created_at: "2026-11-20T15:10:00Z" }] };
        return { status: 201, body: ticket };
      },
      "POST /tickets/12/resolver": (call) => {
        const comment = (call.body as { comment: string }).comment;
        ticket = { ...ticket, status: "RESUELTA", resolution_comment: comment, resolved_at: "2026-11-20T15:30:00Z",
          history: [...ticket.history, { type: "RESOLUCION", actor: ana, body: null, created_at: "2026-11-20T15:30:00Z" }] };
        return { body: ticket };
      },
    });
    const { user, router } = renderApp("/solicitudes");

    // Login → Pendientes.
    await user.type(await screen.findByLabelText("Correo"), "ana@nexo.test");
    await user.type(screen.getByLabelText("Contraseña"), "secreta");
    await user.click(screen.getByRole("button", { name: "Entrar" }));
    expect(await screen.findByText("Agente · Nexo")).toBeInTheDocument();

    // Detalle → Tomar.
    await user.click(await screen.findByRole("link", { name: "Lector de códigos" }));
    await user.click(await screen.findByRole("button", { name: "Tomar" }));
    expect(await screen.findByText("Tomaste la solicitud.")).toBeInTheDocument();

    // Nota → aparece en el historial.
    await user.type(screen.getByLabelText("Nota"), "Reinicié el lector.");
    await user.click(screen.getByRole("button", { name: "Agregar nota" }));
    expect(await screen.findByText("Nota agregada.")).toBeInTheDocument();
    expect(screen.getByText("Reinicié el lector.")).toBeInTheDocument();

    // Resolver → resolución visible y sin más acciones.
    await user.type(screen.getByLabelText("Comentario de resolución"), "Se cambió el cable USB.");
    await user.click(screen.getByRole("button", { name: "Resolver solicitud" }));
    expect(await screen.findByText("Solicitud resuelta.")).toBeInTheDocument();
    expect(screen.getByText("Se cambió el cable USB.")).toBeInTheDocument();
    const history = within(screen.getByRole("heading", { name: "Historial" }).closest("section")!);
    expect(history.getAllByRole("listitem").map((li) => li.querySelector("strong")?.textContent))
      .toEqual(["Creación", "Toma", "Nota", "Resolución"]);
    expect(screen.queryByRole("button", { name: /Tomar|Agregar nota|Resolver solicitud/ })).not.toBeInTheDocument();

    // Volver: Mis solicitudes vacía; aparece en Resueltas.
    await user.click(screen.getByRole("link", { name: "← Volver al listado" }));
    await user.click(await screen.findByRole("button", { name: "Mis solicitudes" }));
    expect(await screen.findByText("No tienes solicitudes en atención.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Resueltas" }));
    const row = (await screen.findByRole("link", { name: "Lector de códigos" })).closest("tr")!;
    expect(within(row).getByText("Resuelta")).toBeInTheDocument();
    expect(within(row).getByText(AGENT.full_name)).toBeInTheDocument();

    // Cerrar sesión.
    await user.click(screen.getByRole("button", { name: "Cerrar sesión" }));
    expect(await screen.findByRole("heading", { name: "Iniciar sesión" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");
    expect(token).toBeNull();
    // Cada acción se envió exactamente una vez.
    for (const route of ["POST /tickets/12/tomar", "POST /tickets/12/notas", "POST /tickets/12/resolver"]) {
      expect(api.callsTo(route)).toHaveLength(1);
    }
  });
});
