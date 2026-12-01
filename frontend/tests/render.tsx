import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouterProvider, createMemoryRouter } from "react-router";

import { setToken } from "../src/auth/session";
import { routes } from "../src/router";

/** Monta la aplicación completa (mismas rutas que producción) en una URL dada. */
export function renderApp(path: string, options: { token?: string } = {}) {
  if (options.token) setToken(options.token);
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const user = userEvent.setup();
  const result = render(<RouterProvider router={router} />);
  return { ...result, router, user };
}
