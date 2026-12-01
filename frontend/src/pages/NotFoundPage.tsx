import { Link } from "react-router";

export function NotFoundPage() {
  return (
    <section>
      <h1>Página no encontrada</h1>
      <p>
        <Link to="/solicitudes">Ir al listado de solicitudes</Link>
      </p>
    </section>
  );
}
