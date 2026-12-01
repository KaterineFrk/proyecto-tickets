import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { useLocation, useNavigate } from "react-router";

import { ApiError, setUnauthorizedHandler } from "../api/client";
import * as api from "../api/endpoints";
import type { User } from "../api/types";
import { MSG_SESSION_EXPIRED, errorMessage } from "../lib/errors";
import { clearToken, getToken, setToken } from "./session";

type AuthState =
  | { status: "checking" }
  | { status: "anonymous" }
  | { status: "error"; message: string }
  | { status: "authenticated"; user: User };

interface AuthContextValue {
  state: AuthState;
  /** Aviso para la pantalla de login (p. ej. sesión vencida). */
  notice: string | null;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  retry: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();
  const location = useLocation();
  const [state, setState] = useState<AuthState>(() =>
    getToken() ? { status: "checking" } : { status: "anonymous" },
  );
  const [notice, setNotice] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  // Al arrancar con un token guardado, se valida con /auth/me antes de mostrar nada protegido.
  useEffect(() => {
    if (state.status !== "checking") return;
    const controller = new AbortController();
    api
      .fetchMe(controller.signal)
      .then((user) => setState({ status: "authenticated", user }))
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) {
          clearToken();
          setState({ status: "anonymous" });
        } else {
          setState({ status: "error", message: errorMessage(error) });
        }
      });
    return () => controller.abort();
  }, [state.status, attempt]);

  // Un 401 en cualquier petición con sesión: se descarta todo y se vuelve al login.
  const pathname = location.pathname;
  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearToken();
      setState({ status: "anonymous" });
      setNotice(MSG_SESSION_EXPIRED);
      navigate("/login", { replace: true, state: { from: pathname } });
    });
    return () => setUnauthorizedHandler(null);
  }, [navigate, pathname]);

  const login = useCallback(async (email: string, password: string) => {
    const result = await api.login(email, password);
    setToken(result.token);
    setNotice(null);
    setState({ status: "authenticated", user: result.user });
  }, []);

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      // Aunque la API no responda, la sesión local se descarta igual.
    } finally {
      clearToken();
      setNotice(null);
      setState({ status: "anonymous" });
      navigate("/login", { replace: true });
    }
  }, [navigate]);

  const retry = useCallback(() => {
    setState({ status: "checking" });
    setAttempt((n) => n + 1);
  }, []);

  const value = useMemo(
    () => ({ state, notice, login, logout, retry }),
    [state, notice, login, logout, retry],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth debe usarse dentro de AuthProvider");
  return value;
}

/** Usuario autenticado; solo dentro de rutas protegidas por RequireAuth. */
export function useCurrentUser(): User {
  const { state } = useAuth();
  if (state.status !== "authenticated") throw new Error("Ruta sin sesión");
  return state.user;
}
