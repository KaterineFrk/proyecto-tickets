import { Link, Outlet } from "react-router";

import { useAuth, useCurrentUser } from "../auth/AuthContext";
import { ROLE_LABEL } from "../lib/labels";
import { useSubmit } from "../lib/useSubmit";

export function Layout() {
  const user = useCurrentUser();
  const { logout } = useAuth();
  const { busy, run } = useSubmit();

  return (
    <>
      <header className="app-header">
        <Link to="/solicitudes" className="brand">
          Mesa de atención
        </Link>
        <div className="who" aria-label="Usuario">
          <span className="who-name">{user.full_name}</span>
          <span className="muted">
            {ROLE_LABEL[user.role]} · {user.organization.name}
          </span>
        </div>
        <button type="button" onClick={() => void run(logout)} disabled={busy} aria-busy={busy}>
          {busy ? "Cerrando…" : "Cerrar sesión"}
        </button>
      </header>
      <main className="page">
        <Outlet />
      </main>
    </>
  );
}
