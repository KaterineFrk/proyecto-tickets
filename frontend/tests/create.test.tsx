// HU-02: crear una solicitud desde el panel (solo Administrador).

import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { FakeResponse } from "./fakeApi";
import { ADMIN, AGENT, apiError, detail, installFakeApi } from "./fakeApi";
import { renderApp } from "./render";

const COMPANIES = { body: [{ id: 10, name: "Comercial Aurora" }, { id: 11, name: "Taller Horizonte" }] };

function openNew(routes: Record<string, FakeResponse | ((...a: never[]) => Promise<FakeResponse>)> = {}) {
  const api = installFakeApi({
    "GET /auth/me": { body: ADMIN },
    "GET /empresas": COMPANIES,
    "GET /tickets": { body: { items: [], next_cursor: null } },
    ...routes,
  });
  return { api, ...renderApp("/solicitudes/nueva", { token: "t" }) };
}

async function fill(user: ReturnType<typeof renderApp>["user"], overrides: Partial<Record<string, string>> = {}) {
  await user.selectOptions(await screen.findByLabelText("Empresa cliente"), overrides["company"] ?? "11");
  await user.type(screen.getByLabelText("Título"), overrides["title"] ?? "  No imprime  ");
  await user.type(screen.getByLabelText("Descripción"), overrides["description"] ?? "La impresora no responde.");
  await user.selectOptions(screen.getByLabelText("Prioridad"), overrides["priority"] ?? "ALTA");
  if (overrides["reference"] !== undefined) await user.type(screen.getByLabelText("Referencia externa (opcional)"), overrides["reference"]);
}

describe("crear solicitud", () => {
  it("el botón Nueva solicitud solo aparece para el Administrador", async () => {
    installFakeApi({ "GET /auth/me": { body: AGENT }, "GET /tickets": { body: { items: [], next_cursor: null } } });
    renderApp("/solicitudes", { token: "t" });
    await screen.findByText("No hay solicitudes pendientes.");
    expect(screen.queryByRole("link", { name: "Nueva solicitud" })).not.toBeInTheDocument();
  });

  it("el Administrador llega desde el listado", async () => {
    const { user } = openNew();
    await screen.findByLabelText("Empresa cliente");
    expect(screen.getByRole("option", { name: "Taller Horizonte" })).toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: "← Volver al listado" }));
    await user.click(await screen.findByRole("link", { name: "Nueva solicitud" }));
    expect(await screen.findByRole("heading", { name: "Nueva solicitud" })).toBeInTheDocument();
  });

  it("un Agente ve un mensaje claro y no consulta el catálogo", async () => {
    const api = installFakeApi({ "GET /auth/me": { body: AGENT } });
    renderApp("/solicitudes/nueva", { token: "t" });
    expect(await screen.findByRole("alert")).toHaveTextContent("Solo un Administrador puede crear solicitudes.");
    expect(screen.queryByLabelText("Título")).not.toBeInTheDocument();
    expect(api.callsTo("GET /empresas")).toHaveLength(0);
  });

  it("201: envía los datos recortados una sola vez y navega al detalle con confirmación", async () => {
    let release: () => void = () => {};
    const { api, user, router } = openNew({
      "POST /tickets": () =>
        new Promise<FakeResponse>((resolve) => {
          release = () => resolve({ status: 201, body: detail({ id: 31, status: "PENDIENTE", assignee: null }), headers: { Location: "/tickets/31" } });
        }),
      "GET /tickets/31": { body: detail({ id: 31, status: "PENDIENTE", assignee: null }) },
    });
    await fill(user, { reference: "   " });
    const submit = screen.getByRole("button", { name: "Crear solicitud" });
    await user.dblClick(submit);
    expect(submit).toBeDisabled();
    release();

    expect(await screen.findByText("Solicitud #31 creada.")).toHaveAttribute("role", "status");
    expect(router.state.location.pathname).toBe("/solicitudes/31");
    expect(api.callsTo("POST /tickets")).toHaveLength(1);
    expect(api.callsTo("POST /tickets")[0]!.body).toEqual({
      client_company_id: 11,
      title: "No imprime",
      description: "La impresora no responde.",
      priority: "ALTA",
      external_reference: null,
    });
  });

  it("validaciones del cliente: campos obligatorios con el error asociado a cada uno", async () => {
    const { api, user } = openNew();
    await screen.findByLabelText("Empresa cliente");
    await user.type(screen.getByLabelText("Título"), "   ");
    await user.click(screen.getByRole("button", { name: "Crear solicitud" }));

    expect(screen.getByLabelText("Empresa cliente")).toHaveAccessibleDescription("Elige una empresa cliente.");
    expect(screen.getByLabelText("Título")).toHaveAccessibleDescription(/El título es obligatorio/);
    expect(screen.getByLabelText("Descripción")).toHaveAccessibleDescription(/La descripción es obligatorio/);
    expect(screen.getByLabelText("Prioridad")).toHaveAccessibleDescription("Elige una prioridad.");
    expect(screen.getByLabelText("Título")).toHaveAttribute("aria-invalid", "true");
    expect(api.callsTo("POST /tickets")).toHaveLength(0);
  });

  it("límites: título de 121 y referencia de 201 caracteres no se envían; los contadores avisan", async () => {
    const { api, user } = openNew();
    await fill(user, { title: "t" });
    await user.click(screen.getByLabelText("Título"));
    await user.paste("x".repeat(120));
    await user.click(screen.getByLabelText("Referencia externa (opcional)"));
    await user.paste("r".repeat(201));
    expect(screen.getByText("121/120")).toHaveClass("over");
    expect(screen.getByText("201/200")).toHaveClass("over");
    await user.click(screen.getByRole("button", { name: "Crear solicitud" }));
    expect(screen.getByLabelText("Título")).toHaveAccessibleDescription(/máximo 120 caracteres/);
    expect(screen.getByLabelText("Referencia externa (opcional)")).toHaveAccessibleDescription(/máximo 200 caracteres/);
    expect(api.callsTo("POST /tickets")).toHaveLength(0);
  });

  it("422 del servidor: mensaje propio bajo cada campo indicado", async () => {
    const { user } = openNew({
      "POST /tickets": apiError(422, "datos_invalidos", {
        details: [
          { campo: "title", mensaje: "String should have at most 120 characters" },
          { campo: "description", mensaje: "Value error" },
        ],
      }),
    });
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Crear solicitud" }));
    await waitFor(() => expect(screen.getByLabelText("Título")).toHaveAccessibleDescription(/entre 1 y 120 caracteres/));
    expect(screen.getByLabelText("Descripción")).toHaveAccessibleDescription(/entre 1 y 4000 caracteres/);
    expect(screen.getByRole("alert")).toHaveTextContent("Revisa los datos del formulario.");
    expect(screen.queryByText(/String should/)).not.toBeInTheDocument();
  });

  it("404: empresa inexistente o de otra organización, marcada en su campo", async () => {
    const { user } = openNew({ "POST /tickets": apiError(404, "no_encontrado") });
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Crear solicitud" }));
    await waitFor(() =>
      expect(screen.getByLabelText("Empresa cliente")).toHaveAccessibleDescription(/no existe o no pertenece a tu organización/),
    );
  });

  it.each([
    [403, "sin_permiso", "No tienes permiso para esta acción."],
    [503, "base_no_disponible", "El servicio no está disponible"],
  ])("%i: mensaje claro", async (status, code, expected) => {
    const { user } = openNew({ "POST /tickets": apiError(status, code) });
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Crear solicitud" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(expected);
    expect(screen.getByLabelText("Título")).toHaveValue("  No imprime  "); // no se pierde lo escrito
  });

  it("si el catálogo no carga: mensaje y reintento", async () => {
    openNew({ "GET /empresas": apiError(503, "base_no_disponible") });
    expect(await screen.findByRole("alert")).toHaveTextContent("El servicio no está disponible");
    expect(screen.getByRole("button", { name: "Reintentar" })).toBeInTheDocument();
  });
});
