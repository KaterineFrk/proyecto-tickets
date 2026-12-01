import { Navigate, Outlet, useLocation } from "react-router";

import { Loading } from "../components/Loading";
import { useAuth } from "./AuthContext";

/** Sin sesión válida no se muestra ninguna página protegida (HU-01:17). */
export function RequireAuth() {
  const { state, retry } = useAuth();
  const location = useLocation();

  if (state.status === "checking") return <Loading text="Verificando la sesión…" />;
  if (state.status === "error") {
    return (
      <main className="page narrow">
        <p role="alert" className="error">{state.message}</p>
        <button type="button" onClick={retry}>Reintentar</button>
      </main>
    );
  }
  if (state.status === "anonymous") {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  }
  return <Outlet />;
}
