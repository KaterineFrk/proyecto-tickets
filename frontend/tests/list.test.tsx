// HU-04: listado por estado, Mis solicitudes, paginación por cursor, vacío y errores.

import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ADMIN, AGENT, apiError, installFakeApi, listItem } from "./fakeApi";
import { renderApp } from "./render";

describe("listado", () => {
  it("Mis solicitudes solo aparece para el Agente", async () => {
    installFakeApi({ "GET /auth/me": { body: ADMIN }, "GET /tickets": { body: { items: [], next_cursor: null } } });
    renderApp("/solicitudes", { token: "t" });
    await screen.findByText("No hay solicitudes pendientes.");
    expect(screen.queryByRole("button", { name: "Mis solicitudes" })).not.toBeInTheDocument();
  });

  it("el Agente ve Mis solicitudes y consulta /tickets/mias", async () => {
    const api = installFakeApi({
      "GET /auth/me": { body: AGENT },
      "GET /tickets": { body: { items: [], next_cursor: null } },
      "GET /tickets/mias": { body: { items: [listItem(3, { status: "EN_ATENCION", assignee: { id: 2, full_name: "Ana Torres" } })], next_cursor: null } },
    });
    const { user, router } = renderApp("/solicitudes", { token: "t" });
    await user.click(await screen.findByRole("button", { name: "Mis solicitudes" }));
    expect(await screen.findByRole("link", { name: "Solicitud 3" })).toBeInTheDocument();
    expect(router.state.location.search).toBe("?estado=MIAS");
    expect(api.callsTo("GET /tickets/mias")).toHaveLength(1);
  });

  it("cada fila muestra id, empresa, título, prioridad, estado, responsable, fecha y Telegram", async () => {
    installFakeApi({
      "GET /auth/me": { body: ADMIN },
      "GET /tickets": {
        body: {
          items: [listItem(5, { status: "EN_ATENCION", priority: "BAJA", assignee: { id: 2, full_name: "Ana Torres" }, telegram: { status: "FALLIDO", synced: false } })],
          next_cursor: null,
        },
      },
    });
    renderApp("/solicitudes?estado=EN_ATENCION", { token: "t" });
    const link = await screen.findByRole("link", { name: "Solicitud 5" });
    expect(link).toHaveAttribute("href", "/solicitudes/5");
    const row = link.closest("tr")!;
    for (const text of ["5", "Comercial Aurora", "Baja", "En atención", "Ana Torres", "Falta sincronizar"]) {
      expect(within(row).getByText(text)).toBeInTheDocument();
    }
    expect(within(row).getByText(/2026/)).toBeInTheDocument();
  });

  it("pide el estado elegido y Cargar más envía el cursor y agrega filas", async () => {
    const api = installFakeApi({
      "GET /auth/me": { body: ADMIN },
      "GET /tickets": (call) =>
        call.query.get("cursor") === "c2"
          ? { body: { items: [listItem(3)], next_cursor: null } }
          : { body: { items: [listItem(1), listItem(2)], next_cursor: "c2" } },
    });
    const { user } = renderApp("/solicitudes?estado=RESUELTA", { token: "t" });
    await screen.findByRole("link", { name: "Solicitud 2" });
    expect(api.callsTo("GET /tickets")[0]!.query.get("estado")).toBe("RESUELTA");

    await user.click(screen.getByRole("button", { name: "Cargar más" }));

    expect(await screen.findByRole("link", { name: "Solicitud 3" })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /^Solicitud \d$/ })).toHaveLength(3);
    const second = api.callsTo("GET /tickets")[1]!;
    expect(second.query.get("cursor")).toBe("c2");
    expect(second.query.get("estado")).toBe("RESUELTA");
    expect(screen.queryByRole("button", { name: "Cargar más" })).not.toBeInTheDocument();
  });

  it("cambiar de pestaña reinicia la lista y Actualizar vuelve a consultar", async () => {
    const api = installFakeApi({
      "GET /auth/me": { body: ADMIN },
      "GET /tickets": (call) => ({
        body: { items: call.query.get("estado") === "PENDIENTE" ? [listItem(1)] : [], next_cursor: null },
      }),
    });
    const { user } = renderApp("/solicitudes", { token: "t" });
    await screen.findByRole("link", { name: "Solicitud 1" });

    await user.click(screen.getByRole("button", { name: "Resueltas" }));
    expect(await screen.findByText("No hay solicitudes resueltas.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Solicitud 1" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Actualizar" }));
    await waitFor(() => expect(api.callsTo("GET /tickets")).toHaveLength(3));
  });

  it("un estado desconocido en la URL muestra Pendientes", async () => {
    const api = installFakeApi({ "GET /auth/me": { body: ADMIN }, "GET /tickets": { body: { items: [], next_cursor: null } } });
    renderApp("/solicitudes?estado=MIAS", { token: "t" }); // el Administrador no tiene MIAS
    await screen.findByText("No hay solicitudes pendientes.");
    expect(api.callsTo("GET /tickets/mias")).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Pendientes" })).toHaveAttribute("aria-pressed", "true");
  });

  it("503: mensaje claro, sin detalles técnicos, y botón para reintentar", async () => {
    installFakeApi({ "GET /auth/me": { body: ADMIN }, "GET /tickets": apiError(503, "base_no_disponible") });
    renderApp("/solicitudes", { token: "t" });
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("El servicio no está disponible. Intenta de nuevo en unos segundos.");
    expect(alert).not.toHaveTextContent("mensaje del servidor");
    expect(within(alert).getByRole("button", { name: "Reintentar" })).toBeInTheDocument();
  });
});
