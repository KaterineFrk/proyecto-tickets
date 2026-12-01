// Acciones del detalle: tomar (HU-06), nota y resolver (HU-07) y reintento de Telegram (HU-05).

import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { TicketDetail } from "../src/api/types";
import type { FakeResponse } from "./fakeApi";
import { ADMIN, AGENT, apiError, detail, installFakeApi } from "./fakeApi";
import { renderApp } from "./render";

const OTHER_AGENT = { ...AGENT, id: 3, full_name: "Luis Pérez", email: "luis@nexo.test" };

const pending = () => detail({ status: "PENDIENTE", assignee: null, taken_at: null, history: [] });
const mine = () => detail(); // EN_ATENCION con Ana (AGENT) como responsable
const resolved = () =>
  detail({ status: "RESUELTA", resolved_at: "2026-11-20T16:00:00Z", resolution_comment: "Listo." });
const failedTelegram = (overrides: Partial<TicketDetail> = {}) =>
  detail({ telegram: { status: "FALLIDO", synced: false, simulated: false, last_error: "Error de red." }, ...overrides });

/** Respuesta que queda en espera hasta llamar a release(): permite probar el doble clic. */
function deferred(response: FakeResponse) {
  let release: () => void = () => {};
  const handler = () =>
    new Promise<FakeResponse>((resolve) => {
      release = () => resolve(response);
    });
  return { handler, release: () => release() };
}

function openAs(user: typeof ADMIN, ticket: TicketDetail, routes: Record<string, Parameters<ReturnType<typeof installFakeApi>["on"]>[1]> = {}) {
  const api = installFakeApi({ "GET /auth/me": { body: user }, [`GET /tickets/${ticket.id}`]: { body: ticket }, ...routes });
  const rendered = renderApp(`/solicitudes/${ticket.id}`, { token: "t" });
  return { api, ...rendered };
}

const buttons = () => screen.queryAllByRole("button").map((b) => b.textContent);

describe("visibilidad de las acciones por rol y estado", () => {
  it.each([
    ["Agente, Pendiente", AGENT, pending(), ["Tomar"]],
    ["Administrador, Pendiente", ADMIN, pending(), []],
    ["Agente responsable, En atención", AGENT, mine(), ["Agregar nota", "Resolver solicitud"]],
    ["otro Agente, En atención", OTHER_AGENT, mine(), []],
    ["Administrador, En atención", ADMIN, mine(), []],
    ["Agente responsable, Resuelta", AGENT, resolved(), []],
    ["Administrador, Telegram sin sincronizar", ADMIN, failedTelegram(), ["Reintentar sincronización"]],
    ["Agente, Telegram sin sincronizar", AGENT, failedTelegram({ assignee: { id: 9, full_name: "Otro" } }), []],
  ])("%s", async (_name, user, ticket, expected) => {
    openAs(user, ticket);
    await screen.findByRole("heading", { level: 1 });
    const actions = ["Tomar", "Agregar nota", "Resolver solicitud", "Reintentar sincronización"];
    expect(buttons().filter((b) => b !== null && actions.includes(b))).toEqual(expected);
  });
});

describe("tomar", () => {
  it("doble clic envía una sola petición, desactiva el botón y muestra el resultado", async () => {
    const response = deferred({ body: detail() });
    const { api, user } = openAs(AGENT, pending(), { "POST /tickets/7/tomar": response.handler });
    const take = await screen.findByRole("button", { name: "Tomar" });

    await user.dblClick(take);
    expect(take).toBeDisabled();
    expect(take).toHaveAttribute("aria-busy", "true");
    response.release();

    expect(await screen.findByRole("status")).toHaveTextContent("Tomaste la solicitud.");
    expect(api.callsTo("POST /tickets/7/tomar")).toHaveLength(1);
    // El detalle se reemplaza con la respuesta: ya no hay botón y aparece el responsable.
    expect(screen.queryByRole("button", { name: "Tomar" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Agregar nota" })).toBeInTheDocument();
  });

  it("Idempotent-Replayed (ya era mía) se trata como éxito", async () => {
    const { user } = openAs(AGENT, pending(), {
      "POST /tickets/7/tomar": { body: detail(), headers: { "Idempotent-Replayed": "true" } },
    });
    await user.click(await screen.findByRole("button", { name: "Tomar" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Ya tenías asignada esta solicitud.");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("409 ya_tomada: dice quién la tomó y refresca el detalle", async () => {
    const { api, user } = openAs(AGENT, pending());
    api.on("POST /tickets/7/tomar", () => {
      api.on("GET /tickets/7", { body: detail({ assignee: { id: 3, full_name: "Luis Pérez" } }) });
      return apiError(409, "ya_tomada", { data: { assignee: { id: 3, full_name: "Luis Pérez" } } });
    });
    await user.click(await screen.findByRole("button", { name: "Tomar" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Ya la tomó Luis Pérez.");
    await waitFor(() => expect(api.callsTo("GET /tickets/7")).toHaveLength(2));
    expect(await screen.findByText("Luis Pérez")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Tomar" })).not.toBeInTheDocument();
  });

  it("409 ya_resuelta: mensaje y refresco", async () => {
    const { api, user } = openAs(AGENT, pending(), { "POST /tickets/7/tomar": apiError(409, "ya_resuelta") });
    api.on("POST /tickets/7/tomar", () => {
      api.on("GET /tickets/7", { body: resolved() });
      return apiError(409, "ya_resuelta");
    });
    await user.click(await screen.findByRole("button", { name: "Tomar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("La solicitud ya está resuelta.");
    expect(await screen.findByText("Listo.")).toBeInTheDocument();
  });

  it.each([
    [403, "sin_permiso", "No tienes permiso para esta acción."],
    [404, "no_encontrado", "La solicitud no existe o no tienes acceso a ella."],
    [429, "limite", "Demasiadas peticiones. Intenta de nuevo en 7 s."],
    [503, "base_no_disponible", "El servicio no está disponible"],
    [500, "error_interno", "Ocurrió un error inesperado."],
  ])("%i: mensaje claro sin texto del servidor", async (status, code, expected) => {
    const response = apiError(status, code);
    if (status === 429) response.headers = { "Retry-After": "7" };
    const { user } = openAs(AGENT, pending(), { "POST /tickets/7/tomar": response });
    await user.click(await screen.findByRole("button", { name: "Tomar" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(expected);
    expect(alert).not.toHaveTextContent("mensaje del servidor");
  });

  it("sin red: mensaje de servicio no disponible", async () => {
    const { user } = openAs(AGENT, pending(), { "POST /tickets/7/tomar": "network-error" });
    await user.click(await screen.findByRole("button", { name: "Tomar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("El servicio no está disponible");
  });

  it("401 cierra la sesión", async () => {
    const { user, router } = openAs(AGENT, pending(), { "POST /tickets/7/tomar": apiError(401, "no_autenticado") });
    await user.click(await screen.findByRole("button", { name: "Tomar" }));
    expect(await screen.findByRole("heading", { name: "Iniciar sesión" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");
  });
});

describe("nota de avance", () => {
  it("envía el texto recortado una sola vez, limpia la caja y muestra la nota nueva", async () => {
    const withNote = detail({
      history: [...mine().history, { type: "NOTA", actor: { kind: "USUARIO", id: 2, name: "Ana Torres" }, body: "Cambié el tóner.", created_at: "2026-11-20T15:20:00Z" }],
    });
    const response = deferred({ status: 201, body: withNote });
    const { api, user } = openAs(AGENT, mine(), { "POST /tickets/7/notas": response.handler });
    const box = await screen.findByLabelText("Nota");
    await user.type(box, "  Cambié el tóner.  ");
    expect(screen.getByText("16/4000")).toBeInTheDocument();

    const submit = screen.getByRole("button", { name: "Agregar nota" });
    await user.dblClick(submit);
    expect(submit).toBeDisabled();
    response.release();

    expect(await screen.findByRole("status")).toHaveTextContent("Nota agregada.");
    expect(api.callsTo("POST /tickets/7/notas")).toHaveLength(1);
    expect(api.callsTo("POST /tickets/7/notas")[0]!.body).toEqual({ body: "Cambié el tóner." });
    expect(screen.getByLabelText("Nota")).toHaveValue("");
    expect(screen.getByText("Cambié el tóner.")).toBeInTheDocument();
  });

  it("vacía o solo espacios: no se envía y el error queda asociado al campo", async () => {
    const { api, user } = openAs(AGENT, mine());
    const box = await screen.findByLabelText("Nota");
    await user.type(box, "   ");
    await user.click(screen.getByRole("button", { name: "Agregar nota" }));
    expect(box).toHaveAccessibleDescription(/La nota es obligatorio|Nota es obligatorio/);
    expect(box).toHaveAttribute("aria-invalid", "true");
    expect(api.callsTo("POST /tickets/7/notas")).toHaveLength(0);
  });

  it("más de 4000 caracteres (contados sin espacios extremos): no se envía", async () => {
    const { api, user } = openAs(AGENT, mine());
    const box = await screen.findByLabelText("Nota");
    await user.click(box);
    await user.paste("x".repeat(4001));
    expect(screen.getByText("4001/4000")).toHaveClass("over");
    await user.click(screen.getByRole("button", { name: "Agregar nota" }));
    expect(box).toHaveAccessibleDescription(/máximo 4000 caracteres/);
    expect(api.callsTo("POST /tickets/7/notas")).toHaveLength(0);
  });

  it("422 del servidor: mensaje propio bajo el campo, sin el texto técnico", async () => {
    const { user } = openAs(AGENT, mine(), {
      "POST /tickets/7/notas": apiError(422, "datos_invalidos", { details: [{ campo: "body", mensaje: "String should have at most 4000 characters" }] }),
    });
    const box = await screen.findByLabelText("Nota");
    await user.type(box, "hola");
    await user.click(screen.getByRole("button", { name: "Agregar nota" }));
    await waitFor(() => expect(box).toHaveAccessibleDescription(/entre 1 y 4000 caracteres/));
    expect(screen.queryByText(/String should/)).not.toBeInTheDocument();
    expect(box).toHaveValue("hola");
  });

  it("409 no_admite_notas: mensaje en la página aunque el formulario desaparezca", async () => {
    const { api, user } = openAs(AGENT, mine());
    api.on("POST /tickets/7/notas", () => {
      api.on("GET /tickets/7", { body: resolved() });
      return apiError(409, "no_admite_notas");
    });
    await user.type(await screen.findByLabelText("Nota"), "tarde");
    await user.click(screen.getByRole("button", { name: "Agregar nota" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("ya está resuelta: no admite más notas");
    await waitFor(() => expect(screen.queryByLabelText("Nota")).not.toBeInTheDocument());
    expect(screen.getByRole("alert")).toBeInTheDocument();
  });

  it.each([
    [403, "sin_permiso", "No tienes permiso para esta acción."],
    [404, "no_encontrado", "La solicitud no existe o no tienes acceso a ella."],
    [413, "cuerpo_demasiado_grande", "El texto es demasiado largo."],
  ])("%i: mensaje claro", async (status, code, expected) => {
    const { user } = openAs(AGENT, mine(), { "POST /tickets/7/notas": apiError(status, code) });
    await user.type(await screen.findByLabelText("Nota"), "hola");
    await user.click(screen.getByRole("button", { name: "Agregar nota" }));
    expect(await screen.findByText(expected)).toBeInTheDocument();
  });
});

describe("resolver", () => {
  it("pide confirmación, envía una sola vez y muestra la resolución", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const response = deferred({ body: detail({ status: "RESUELTA", resolution_comment: "Se cambió el cable.", resolved_at: "2026-11-20T16:00:00Z" }) });
    const { api, user } = openAs(AGENT, mine(), { "POST /tickets/7/resolver": response.handler });
    await user.type(await screen.findByLabelText("Comentario de resolución"), "Se cambió el cable.");
    const submit = screen.getByRole("button", { name: "Resolver solicitud" });
    await user.dblClick(submit);
    response.release();

    expect(await screen.findByRole("status")).toHaveTextContent("Solicitud resuelta.");
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(api.callsTo("POST /tickets/7/resolver")).toHaveLength(1);
    expect(api.callsTo("POST /tickets/7/resolver")[0]!.body).toEqual({ comment: "Se cambió el cable." });
    expect(screen.getByRole("heading", { name: "Resolución" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Resolver solicitud" })).not.toBeInTheDocument();
  });

  it("si se cancela la confirmación no se envía nada", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    const { api, user } = openAs(AGENT, mine());
    await user.type(await screen.findByLabelText("Comentario de resolución"), "Listo");
    await user.click(screen.getByRole("button", { name: "Resolver solicitud" }));
    expect(api.callsTo("POST /tickets/7/resolver")).toHaveLength(0);
  });

  it("comentario vacío: error bajo el campo y sin petición", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const { api, user } = openAs(AGENT, mine());
    await user.click(await screen.findByRole("button", { name: "Resolver solicitud" }));
    expect(screen.getByLabelText("Comentario de resolución")).toHaveAccessibleDescription(/obligatorio/);
    expect(confirm).not.toHaveBeenCalled();
    expect(api.callsTo("POST /tickets/7/resolver")).toHaveLength(0);
  });

  it("repetir con el mismo comentario (Idempotent-Replayed) es éxito", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { user } = openAs(AGENT, mine(), {
      "POST /tickets/7/resolver": { body: resolved(), headers: { "Idempotent-Replayed": "true" } },
    });
    await user.type(await screen.findByLabelText("Comentario de resolución"), "Listo.");
    await user.click(screen.getByRole("button", { name: "Resolver solicitud" }));
    expect(await screen.findByRole("status")).toHaveTextContent("ya estaba resuelta con ese mismo comentario");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("409 resolucion_distinta: explica que se conserva el original y muestra la resolución vigente", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { api, user } = openAs(AGENT, mine());
    api.on("POST /tickets/7/resolver", () => {
      api.on("GET /tickets/7", { body: resolved() });
      return apiError(409, "resolucion_distinta");
    });
    await user.type(await screen.findByLabelText("Comentario de resolución"), "Otro comentario");
    await user.click(screen.getByRole("button", { name: "Resolver solicitud" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("ya se resolvió con otro comentario; se conserva el original");
    expect(await screen.findByText("Listo.")).toBeInTheDocument();
  });

  it("422 del servidor: mensaje bajo el comentario", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { user } = openAs(AGENT, mine(), {
      "POST /tickets/7/resolver": apiError(422, "datos_invalidos", { details: [{ campo: "comment", mensaje: "x" }] }),
    });
    const box = await screen.findByLabelText("Comentario de resolución");
    await user.type(box, "Listo");
    await user.click(screen.getByRole("button", { name: "Resolver solicitud" }));
    await waitFor(() => expect(box).toHaveAccessibleDescription(/entre 1 y 4000 caracteres/));
  });
});

describe("reintentar Telegram", () => {
  it("doble clic envía una sola vez y muestra el estado sincronizado", async () => {
    const response = deferred({ body: detail({ telegram: { status: "SINCRONIZADO", synced: true, simulated: false, last_error: null } }) });
    const { api, user } = openAs(ADMIN, failedTelegram(), { "POST /tickets/7/telegram/reintentar": response.handler });
    const retry = await screen.findByRole("button", { name: "Reintentar sincronización" });
    await user.dblClick(retry);
    expect(retry).toBeDisabled();
    response.release();

    expect(await screen.findByRole("status")).toHaveTextContent("Telegram quedó sincronizado.");
    expect(api.callsTo("POST /tickets/7/telegram/reintentar")).toHaveLength(1);
    expect(screen.getByText("Sincronizado")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reintentar sincronización" })).not.toBeInTheDocument();
  });

  it("200 con un nuevo fallo: muestra el último error nuevo y deja el botón", async () => {
    const { user } = openAs(ADMIN, failedTelegram(), {
      "POST /tickets/7/telegram/reintentar": {
        body: failedTelegram({ telegram: { status: "FALLIDO", synced: false, simulated: false, last_error: "Telegram respondió 403: Forbidden" } }),
      },
    });
    await user.click(await screen.findByRole("button", { name: "Reintentar sincronización" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Telegram volvió a fallar");
    expect(screen.getByText("Telegram respondió 403: Forbidden")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reintentar sincronización" })).toBeEnabled();
  });

  it("409 sincronizacion_en_curso: mensaje claro", async () => {
    const { user } = openAs(ADMIN, failedTelegram(), {
      "POST /tickets/7/telegram/reintentar": apiError(409, "sincronizacion_en_curso"),
    });
    await user.click(await screen.findByRole("button", { name: "Reintentar sincronización" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Otro Administrador está sincronizando con Telegram");
  });
});

describe("candado común", () => {
  it("mientras se envía una nota, Resolver también queda desactivado", async () => {
    const response = deferred({ status: 201, body: mine() });
    const { user } = openAs(AGENT, mine(), { "POST /tickets/7/notas": response.handler });
    await user.type(await screen.findByLabelText("Nota"), "hola");
    await user.click(screen.getByRole("button", { name: "Agregar nota" }));
    const resolveSection = screen.getByRole("heading", { name: "Resolver" }).closest("section")!;
    expect(within(resolveSection).getByRole("button")).toBeDisabled();
    response.release();
    await waitFor(() => expect(within(resolveSection).getByRole("button")).toBeEnabled());
  });
});
