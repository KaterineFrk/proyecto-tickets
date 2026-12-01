// Mensajes de error, fechas y reglas estáticas de seguridad del código fuente.

import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { ApiError, NETWORK_ERROR_STATUS } from "../src/api/client";
import { formatDateTime } from "../src/lib/dates";
import { errorMessage } from "../src/lib/errors";

describe("mensajes de error", () => {
  const cases: [ApiError, string][] = [
    [new ApiError(NETWORK_ERROR_STATUS, "red", "x"), "El servicio no está disponible"],
    [new ApiError(403, "sin_permiso", "x"), "No tienes permiso para esta acción."],
    [new ApiError(404, "no_encontrado", "x"), "La solicitud no existe o no tienes acceso a ella."],
    [new ApiError(409, "ya_tomada", "x", { data: { assignee: { id: 2, full_name: "Ana Torres" } } }), "Ya la tomó Ana Torres."],
    [new ApiError(409, "ya_resuelta", "x"), "La solicitud ya está resuelta."],
    [new ApiError(409, "sincronizacion_en_curso", "x"), "Otro Administrador está sincronizando"],
    [new ApiError(413, "cuerpo_demasiado_grande", "x"), "El texto es demasiado largo."],
    [new ApiError(422, "datos_invalidos", "x"), "Revisa los datos del formulario."],
    [new ApiError(429, "limite", "x", { retryAfter: 30 }), "Intenta de nuevo en 30 s."],
    [new ApiError(500, "error_interno", "Traceback (most recent call last)"), "Ocurrió un error inesperado."],
    [new ApiError(503, "base_no_disponible", "x"), "El servicio no está disponible"],
  ];
  it.each(cases)("%o", (error, expected) => {
    expect(errorMessage(error)).toContain(expected);
  });

  it("nunca repite el mensaje técnico del servidor", () => {
    expect(errorMessage(new ApiError(500, "x", "SELECT * FROM users"))).not.toContain("SELECT");
    expect(errorMessage(new Error("detalle interno"))).toBe("Ocurrió un error inesperado. Intenta de nuevo.");
  });

  it("401 en el login dice credenciales incorrectas; fuera del login, sesión vencida", () => {
    const error = new ApiError(401, "no_autenticado", "x");
    expect(errorMessage(error, "login")).toBe("Correo o contraseña incorrectos.");
    expect(errorMessage(error)).toContain("Tu sesión expiró");
  });
});

describe("fechas", () => {
  it("muestran la zona horaria", () => {
    const text = formatDateTime("2026-11-20T15:00:00Z", "America/Mexico_City");
    expect(text).toContain("2026");
    expect(text).toMatch(/09:00/);
    expect(text).toMatch(/GMT-6|CST/);
  });

  it("una fecha inválida no rompe la pantalla", () => {
    expect(formatDateTime("no-es-fecha")).toBe("—");
  });
});

describe("reglas del código fuente", () => {
  function sourceFiles(dir: string): string[] {
    return readdirSync(dir).flatMap((name) => {
      const path = join(dir, name);
      return statSync(path).isDirectory() ? sourceFiles(path) : [path];
    });
  }
  const files = sourceFiles(join(process.cwd(), "src")).map((path) => ({
    path,
    text: readFileSync(path, "utf8"),
  }));

  it.each([
    ["dangerouslySetInnerHTML", /dangerouslySetInnerHTML/],
    ["innerHTML / outerHTML", /\.(inner|outer)HTML\b/],
    ["eval / new Function", /\beval\(|new Function\(/],
    ["console.*", /\bconsole\./],
    ["localStorage", /\blocalStorage\b/],
    ["variables VITE_* (llegan al navegador)", /VITE_/],
  ])("no usa %s", (_name, pattern) => {
    const offenders = files.filter((f) => pattern.test(f.text)).map((f) => f.path);
    expect(offenders).toEqual([]);
  });
});
