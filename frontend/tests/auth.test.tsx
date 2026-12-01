// HU-01: inicio de sesión, sesión, cierre de sesión y 401.

import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { getToken } from "../src/auth/session";
import { ADMIN, AGENT, apiError, installFakeApi } from "./fakeApi";
import { renderApp } from "./render";

const EMPTY_PAGE = { body: { items: [], next_cursor: null } };

async function fillLogin(user: ReturnType<typeof renderApp>["user"], password = "secreta") {
  await user.type(screen.getByLabelText("Correo"), "carla@nexo.test");
  await user.type(screen.getByLabelText("Contraseña"), password);
  await user.click(screen.getByRole("button", { name: "Entrar" }));
}

describe("inicio de sesión", () => {
  it("sin sesión, una página protegida redirige al login sin consultar la API", async () => {
    const api = installFakeApi();
    const { router } = renderApp("/solicitudes/7");
    expect(await screen.findByRole("heading", { name: "Iniciar sesión" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");
    expect(api.calls).toHaveLength(0);
  });

  it("credenciales inválidas: mensaje genérico y se borra la contraseña", async () => {
    installFakeApi({ "POST /auth/login": apiError(401, "no_autenticado") });
    const { user } = renderApp("/login");
    await fillLogin(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("Correo o contraseña incorrectos.");
    expect(screen.getByLabelText("Contraseña")).toHaveValue("");
    expect(getToken()).toBeNull();
  });

  it("429 muestra cuánto esperar", async () => {
    installFakeApi({
      "POST /auth/login": { ...apiError(429, "demasiados_intentos"), headers: { "Retry-After": "120" } },
    });
    const { user } = renderApp("/login");
    await fillLogin(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("Intenta de nuevo en 2 min");
  });

  it("login correcto: muestra nombre, rol y organización y guarda el token solo en sessionStorage", async () => {
    const api = installFakeApi({
      "POST /auth/login": { body: { token: "tok-123", token_type: "bearer", expires_at: "2026-11-21T00:00:00Z", user: ADMIN } },
      "GET /tickets": EMPTY_PAGE,
    });
    const { user, router } = renderApp("/login");
    await fillLogin(user);

    expect(await screen.findByText("Carla Méndez")).toBeInTheDocument();
    expect(screen.getByText("Administrador · Nexo")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/solicitudes");
    expect(window.sessionStorage.getItem("mesa.session-token")).toBe("tok-123");
    expect(window.localStorage.length).toBe(0);
    // El login no envía token; las peticiones siguientes sí.
    expect(api.callsTo("POST /auth/login")[0]!.headers["Authorization"]).toBeUndefined();
    await waitFor(() => expect(api.callsTo("GET /tickets")).toHaveLength(1));
    expect(api.callsTo("GET /tickets")[0]!.headers["Authorization"]).toBe("Bearer tok-123");
  });

  it("doble clic en Entrar envía una sola petición", async () => {
    let release: () => void = () => {};
    const api = installFakeApi({
      "POST /auth/login": () =>
        new Promise((resolve) => {
          release = () => resolve(apiError(401, "no_autenticado"));
        }),
    });
    const { user } = renderApp("/login");
    await user.type(screen.getByLabelText("Correo"), "carla@nexo.test");
    await user.type(screen.getByLabelText("Contraseña"), "x");
    const button = screen.getByRole("button", { name: "Entrar" });
    await user.dblClick(button);
    expect(screen.getByRole("button", { name: "Entrando…" })).toBeDisabled();
    release();
    await screen.findByRole("alert");
    expect(api.callsTo("POST /auth/login")).toHaveLength(1);
  });

  it("con token guardado se valida con /auth/me antes de mostrar la página", async () => {
    installFakeApi({ "GET /auth/me": { body: AGENT }, "GET /tickets": EMPTY_PAGE });
    renderApp("/solicitudes", { token: "tok" });
    expect(screen.getByText("Verificando la sesión…")).toBeInTheDocument();
    expect(await screen.findByText("Agente · Nexo")).toBeInTheDocument();
  });

  it("token vencido al arrancar: vuelve al login y lo borra", async () => {
    installFakeApi({ "GET /auth/me": apiError(401, "no_autenticado") });
    renderApp("/solicitudes", { token: "viejo" });
    expect(await screen.findByRole("heading", { name: "Iniciar sesión" })).toBeInTheDocument();
    expect(getToken()).toBeNull();
  });

  it("API caída al validar la sesión: mensaje claro y botón para reintentar", async () => {
    installFakeApi({ "GET /auth/me": "network-error" });
    renderApp("/solicitudes", { token: "tok" });
    expect(await screen.findByRole("alert")).toHaveTextContent("El servicio no está disponible");
    expect(screen.getByRole("button", { name: "Reintentar" })).toBeInTheDocument();
  });
});

describe("sesión activa", () => {
  it("un 401 en cualquier petición limpia la sesión y lleva al login con aviso", async () => {
    installFakeApi({ "GET /auth/me": { body: ADMIN }, "GET /tickets": apiError(401, "no_autenticado") });
    const { router } = renderApp("/solicitudes", { token: "revocado" });
    expect(await screen.findByText(/Tu sesión expiró o se cerró/)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");
    expect(getToken()).toBeNull();
    expect(screen.queryByText("Carla Méndez")).not.toBeInTheDocument();
  });

  it("cerrar sesión revoca en la API, borra el token y vuelve al login", async () => {
    const api = installFakeApi({
      "GET /auth/me": { body: ADMIN },
      "GET /tickets": EMPTY_PAGE,
      "POST /auth/logout": { status: 204 },
    });
    const { user, router } = renderApp("/solicitudes", { token: "tok" });
    await user.click(await screen.findByRole("button", { name: "Cerrar sesión" }));

    expect(await screen.findByRole("heading", { name: "Iniciar sesión" })).toBeInTheDocument();
    expect(api.callsTo("POST /auth/logout")[0]!.headers["Authorization"]).toBe("Bearer tok");
    expect(getToken()).toBeNull();
    expect(window.sessionStorage.length).toBe(0);
    expect(router.state.location.pathname).toBe("/login");
  });

  it("cerrar sesión sin red también borra la sesión local", async () => {
    installFakeApi({
      "GET /auth/me": { body: ADMIN },
      "GET /tickets": EMPTY_PAGE,
      "POST /auth/logout": "network-error",
    });
    const { user } = renderApp("/solicitudes", { token: "tok" });
    await user.click(await screen.findByRole("button", { name: "Cerrar sesión" }));
    expect(await screen.findByRole("heading", { name: "Iniciar sesión" })).toBeInTheDocument();
    expect(getToken()).toBeNull();
  });

  it("después del login vuelve a la página que se pidió (solo rutas internas)", async () => {
    installFakeApi({
      "POST /auth/login": { body: { token: "t", token_type: "bearer", expires_at: "2026-11-21T00:00:00Z", user: ADMIN } },
      "GET /tickets/7": apiError(404, "no_encontrado"),
    });
    const { user, router } = renderApp("/solicitudes/7");
    await screen.findByRole("heading", { name: "Iniciar sesión" });
    await fillLogin(user);
    await waitFor(() => expect(router.state.location.pathname).toBe("/solicitudes/7"));
  });
});
