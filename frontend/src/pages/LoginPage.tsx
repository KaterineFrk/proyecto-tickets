import { useState } from "react";
import type { FormEvent } from "react";
import { Navigate, useLocation } from "react-router";

import { useAuth } from "../auth/AuthContext";
import { errorMessage } from "../lib/errors";
import { useSubmit } from "../lib/useSubmit";

function safeFrom(state: unknown): string {
  // Solo rutas internas: evita redirecciones abiertas a otro sitio.
  const from = typeof state === "object" && state !== null ? (state as { from?: unknown }).from : null;
  return typeof from === "string" && from.startsWith("/") && !from.startsWith("//") && from !== "/login"
    ? from
    : "/solicitudes";
}

export function LoginPage() {
  const { state, notice, login } = useAuth();
  const location = useLocation();
  const { busy, run } = useSubmit();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);

  if (state.status === "authenticated") return <Navigate to={safeFrom(location.state)} replace />;

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void run(async () => {
      setError(null);
      try {
        await login(email, password);
      } catch (err) {
        setPassword("");
        setError(errorMessage(err, "login"));
      }
    });
  }

  return (
    <main className="page narrow">
      <h1>Mesa de atención</h1>
      <h2>Iniciar sesión</h2>
      {notice && !error ? (
        <p className="notice" role="status">
          {notice}
        </p>
      ) : null}
      <form onSubmit={onSubmit} aria-describedby={error ? "login-error" : undefined}>
        <label htmlFor="email">Correo</label>
        <input
          id="email"
          type="email"
          autoComplete="username"
          required
          maxLength={254}
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <label htmlFor="password">Contraseña</label>
        <input
          id="password"
          type="password"
          autoComplete="current-password"
          required
          maxLength={256}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        {error ? (
          <p id="login-error" className="error" role="alert">
            {error}
          </p>
        ) : null}
        <button type="submit" disabled={busy} aria-busy={busy}>
          {busy ? "Entrando…" : "Entrar"}
        </button>
      </form>
    </main>
  );
}
