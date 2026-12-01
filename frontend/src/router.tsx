import { Navigate, Outlet } from "react-router";
import type { RouteObject } from "react-router";

import { AuthProvider } from "./auth/AuthContext";
import { RequireAuth } from "./auth/RequireAuth";
import { Layout } from "./components/Layout";
import { LoginPage } from "./pages/LoginPage";
import { NewTicketPage } from "./pages/NewTicketPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { TicketDetailPage } from "./pages/TicketDetailPage";
import { TicketListPage } from "./pages/TicketListPage";

function Root() {
  return (
    <AuthProvider>
      <Outlet />
    </AuthProvider>
  );
}

// Se exportan las rutas para que las pruebas usen createMemoryRouter con la misma definición.
export const routes: RouteObject[] = [
  {
    element: <Root />,
    children: [
      { path: "/login", element: <LoginPage /> },
      {
        element: <RequireAuth />,
        children: [
          {
            element: <Layout />,
            children: [
              { path: "/", element: <Navigate to="/solicitudes" replace /> },
              { path: "/solicitudes", element: <TicketListPage /> },
              { path: "/solicitudes/nueva", element: <NewTicketPage /> },
              { path: "/solicitudes/:id", element: <TicketDetailPage /> },
              { path: "*", element: <NotFoundPage /> },
            ],
          },
        ],
      },
    ],
  },
];
