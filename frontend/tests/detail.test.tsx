// HU-04 (detalle), HU-05 (estado de Telegram) y texto plano sin interpretar (alcance.md:30).

import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ADMIN, AGENT, apiError, detail, installFakeApi } from "./fakeApi";
import { renderApp } from "./render";

describe("detalle", () => {
  it("muestra los datos del registro y el historial en orden", async () => {
    installFakeApi({ "GET /auth/me": { body: AGENT }, "GET /tickets/7": { body: detail() } });
    renderApp("/solicitudes/7", { token: "t" });

    expect(await screen.findByRole("heading", { name: /#7\s+No imprime etiquetas/ })).toBeInTheDocument();
    for (const text of ["Comercial Aurora", "La impresora de la bodega no responde.", "ERP-123", "Usuario · Carla Méndez", "En atención", "Alta"]) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
    const items = within(screen.getByRole("list")).getAllByRole("listitem");
    expect(items.map((li) => li.querySelector("strong")?.textContent)).toEqual(["Creación", "Toma", "Nota"]);
    expect(items[2]).toHaveTextContent("Revisando el cable.");
    expect(items[2]).toHaveTextContent("Ana Torres");
  });

  it("muestra la resolución y el origen Integración", async () => {
    installFakeApi({
      "GET /auth/me": { body: ADMIN },
      "GET /tickets/7": {
        body: detail({
          status: "RESUELTA",
          resolved_at: "2026-11-20T16:00:00Z",
          resolution_comment: "Se cambió el cable.",
          origin: { type: "INTEGRACION", creator: { kind: "CREDENCIAL", id: 4, name: "ERP Aurora" } },
        }),
      },
    });
    renderApp("/solicitudes/7", { token: "t" });
    expect(await screen.findByRole("heading", { name: "Resolución" })).toBeInTheDocument();
    expect(screen.getByText("Se cambió el cable.")).toBeInTheDocument();
    expect(screen.getByText("Integración · ERP Aurora (integración)")).toBeInTheDocument();
  });

  it("Telegram pendiente: indica que falta sincronizar y muestra el error al Administrador", async () => {
    installFakeApi({
      "GET /auth/me": { body: ADMIN },
      "GET /tickets/7": {
        body: detail({ telegram: { status: "FALLIDO", synced: false, simulated: false, last_error: "Telegram respondió 401: Unauthorized" } }),
      },
    });
    renderApp("/solicitudes/7", { token: "t" });
    expect(await screen.findByText("Falló la sincronización")).toBeInTheDocument();
    expect(screen.getByText(/no refleja todavía el estado actual/)).toBeInTheDocument();
    expect(screen.getByText("Telegram respondió 401: Unauthorized")).toBeInTheDocument();
  });

  it("Telegram simulado se identifica expresamente", async () => {
    installFakeApi({
      "GET /auth/me": { body: AGENT },
      "GET /tickets/7": { body: detail({ telegram: { status: "SINCRONIZADO", synced: true, simulated: true, last_error: null } }) },
    });
    renderApp("/solicitudes/7", { token: "t" });
    expect(await screen.findByText("Sincronizado")).toBeInTheDocument();
    expect(screen.getByText(/simulado: no se envía al chat real/)).toBeInTheDocument();
    expect(screen.queryByText(/Último error/)).not.toBeInTheDocument();
  });

  it("404 (inexistente o de otra organización): mensaje genérico sin confirmar nada", async () => {
    installFakeApi({ "GET /auth/me": { body: AGENT }, "GET /tickets/999": apiError(404, "no_encontrado") });
    renderApp("/solicitudes/999", { token: "t" });
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("La solicitud no existe o no tienes acceso a ella.");
    expect(within(alert).queryByRole("button")).not.toBeInTheDocument();
  });

  it("un id inválido no se consulta", async () => {
    const api = installFakeApi({ "GET /auth/me": { body: AGENT } });
    renderApp("/solicitudes/abc", { token: "t" });
    expect(await screen.findByRole("alert")).toHaveTextContent("La solicitud no existe");
    expect(api.calls.map((c) => c.path)).toEqual(["/auth/me"]);
  });

  it("el texto de usuarios se muestra como texto, sin interpretar HTML", async () => {
    const malicious = '<img src=x onerror="alert(1)">';
    installFakeApi({
      "GET /auth/me": { body: AGENT },
      "GET /tickets/7": {
        body: detail({
          title: malicious,
          description: "<script>alert(2)</script>",
          history: [{ type: "NOTA", actor: { kind: "USUARIO", id: 2, name: "<b>Ana</b>" }, body: "<a href='javascript:x'>clic</a>", created_at: "2026-11-20T15:10:00Z" }],
        }),
      },
    });
    const { container } = renderApp("/solicitudes/7", { token: "t" });
    expect(await screen.findByText(malicious)).toBeInTheDocument();
    expect(screen.getByText("<script>alert(2)</script>")).toBeInTheDocument();
    expect(container.querySelector("img, script, b, a[href^='javascript']")).toBeNull();
  });
});
