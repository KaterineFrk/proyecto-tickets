import { useEffect, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { Link, useNavigate } from "react-router";

import { ApiError } from "../api/client";
import { createTicket, listCompanies } from "../api/endpoints";
import type { Company, Priority } from "../api/types";
import { useCurrentUser } from "../auth/AuthContext";
import { CharCounter } from "../components/CharCounter";
import { ErrorMessage } from "../components/ErrorMessage";
import { Loading } from "../components/Loading";
import { errorMessage } from "../lib/errors";
import { PRIORITY_LABEL } from "../lib/labels";
import { LIMITS, lengthError, textLength } from "../lib/text";
import { useSubmit } from "../lib/useSubmit";

type FieldName = "client_company_id" | "title" | "description" | "priority" | "external_reference";
type FieldErrors = Partial<Record<FieldName, string>>;

const PRIORITIES: Priority[] = ["ALTA", "NORMAL", "BAJA"];

// Mensajes propios para un 422 (los de la API vienen de Pydantic, en inglés y técnicos).
const SERVER_FIELD_MESSAGES: Record<FieldName, string> = {
  client_company_id: "Elige una empresa cliente.",
  title: `El título debe tener entre 1 y ${LIMITS.title} caracteres.`,
  description: `La descripción debe tener entre 1 y ${LIMITS.description} caracteres.`,
  priority: "Elige una prioridad.",
  external_reference: `La referencia admite como máximo ${LIMITS.reference} caracteres.`,
};

function isFieldName(value: string): value is FieldName {
  return value in SERVER_FIELD_MESSAGES;
}

interface Values {
  companyId: string;
  title: string;
  description: string;
  priority: Priority | "";
  reference: string;
}

function validate(values: Values): FieldErrors {
  const errors: FieldErrors = {};
  if (!values.companyId) errors.client_company_id = "Elige una empresa cliente.";
  const title = lengthError(values.title, "El título", LIMITS.title);
  if (title) errors.title = title;
  const description = lengthError(values.description, "La descripción", LIMITS.description);
  if (description) errors.description = description;
  if (!values.priority) errors.priority = "Elige una prioridad.";
  if (textLength(values.reference) > LIMITS.reference) {
    errors.external_reference = SERVER_FIELD_MESSAGES.external_reference;
  }
  return errors;
}

function Field(props: {
  id: string;
  label: string;
  error: string | undefined;
  hint?: ReactNode;
  children: (describedBy: string | undefined, invalid: true | undefined) => ReactNode;
}) {
  const errorId = `${props.id}-error`;
  const hintId = `${props.id}-hint`;
  const describedBy = [props.hint ? hintId : null, props.error ? errorId : null].filter(Boolean).join(" ");
  return (
    <div className="field">
      <label htmlFor={props.id}>{props.label}</label>
      {props.children(describedBy || undefined, props.error ? true : undefined)}
      <div className="field-foot">
        {props.error ? (
          <span id={errorId} className="field-error">
            {props.error}
          </span>
        ) : (
          <span />
        )}
        {props.hint ? <span id={hintId}>{props.hint}</span> : null}
      </div>
    </div>
  );
}

/** HU-02: el Administrador registra una solicitud para una empresa de su catálogo. */
export function NewTicketPage() {
  const user = useCurrentUser();
  const navigate = useNavigate();
  const { busy, run } = useSubmit();
  const isAdmin = user.role === "ADMIN";

  const [companies, setCompanies] = useState<Company[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [values, setValues] = useState<Values>({
    companyId: "",
    title: "",
    description: "",
    priority: "",
    reference: "",
  });
  const [errors, setErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    if (!isAdmin) return;
    const controller = new AbortController();
    setLoadError(null);
    setCompanies(null);
    listCompanies(controller.signal)
      .then(setCompanies)
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setLoadError(errorMessage(err));
      });
    return () => controller.abort();
  }, [isAdmin, reloadKey]);

  if (!isAdmin) {
    // HU-02:36: un Agente no crea solicitudes (la API también responde 403).
    return (
      <section>
        <h1>Nueva solicitud</h1>
        <p className="error-box-inline" role="alert">
          Solo un Administrador puede crear solicitudes.
        </p>
        <p>
          <Link to="/solicitudes">Volver al listado</Link>
        </p>
      </section>
    );
  }

  function set<K extends keyof Values>(key: K, value: Values[K]) {
    setValues((prev) => ({ ...prev, [key]: value }));
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void run(async () => {
      setFormError(null);
      const found = validate(values);
      setErrors(found);
      if (Object.keys(found).length > 0) return;
      try {
        const reference = values.reference.trim();
        const created = await createTicket({
          client_company_id: Number(values.companyId),
          title: values.title.trim(),
          description: values.description.trim(),
          priority: values.priority as Priority,
          external_reference: reference === "" ? null : reference,
        });
        navigate(`/solicitudes/${created.id}`, {
          state: { flash: `Solicitud #${created.id} creada.` },
        });
      } catch (err) {
        if (err instanceof ApiError && err.status === 422) {
          const serverErrors: FieldErrors = {};
          for (const detail of err.details) {
            if (isFieldName(detail.campo)) serverErrors[detail.campo] = SERVER_FIELD_MESSAGES[detail.campo];
          }
          setErrors(serverErrors);
          setFormError(errorMessage(err));
        } else if (err instanceof ApiError && err.status === 404) {
          // Empresa inexistente o de otra organización (alcance.md:34).
          setErrors({ client_company_id: "La empresa elegida no existe o no pertenece a tu organización." });
          setReloadKey((k) => k + 1);
        } else {
          setFormError(errorMessage(err));
        }
      }
    });
  }

  return (
    <section aria-labelledby="new-title">
      <p>
        <Link to="/solicitudes">← Volver al listado</Link>
      </p>
      <h1 id="new-title">Nueva solicitud</h1>

      {loadError ? (
        <ErrorMessage message={loadError} onRetry={() => setReloadKey((k) => k + 1)} />
      ) : companies === null ? (
        <Loading text="Cargando empresas clientes…" />
      ) : companies.length === 0 ? (
        <p className="empty">Tu organización no tiene empresas clientes registradas.</p>
      ) : (
        <form onSubmit={onSubmit} noValidate className="ticket-form">
          <Field id="company" label="Empresa cliente" error={errors.client_company_id}>
            {(describedBy, invalid) => (
              <select
                id="company"
                value={values.companyId}
                onChange={(e) => set("companyId", e.target.value)}
                aria-describedby={describedBy}
                aria-invalid={invalid}
              >
                <option value="">Selecciona una empresa…</option>
                {companies.map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    {c.name}
                  </option>
                ))}
              </select>
            )}
          </Field>

          <Field
            id="title"
            label="Título"
            error={errors.title}
            hint={<CharCounter id="title-count" value={values.title} max={LIMITS.title} />}
          >
            {(describedBy, invalid) => (
              <input
                id="title"
                type="text"
                value={values.title}
                onChange={(e) => set("title", e.target.value)}
                aria-describedby={describedBy}
                aria-invalid={invalid}
              />
            )}
          </Field>

          <Field
            id="description"
            label="Descripción"
            error={errors.description}
            hint={<CharCounter id="description-count" value={values.description} max={LIMITS.description} />}
          >
            {(describedBy, invalid) => (
              <textarea
                id="description"
                rows={6}
                value={values.description}
                onChange={(e) => set("description", e.target.value)}
                aria-describedby={describedBy}
                aria-invalid={invalid}
              />
            )}
          </Field>

          <Field id="priority" label="Prioridad" error={errors.priority}>
            {(describedBy, invalid) => (
              <select
                id="priority"
                value={values.priority}
                onChange={(e) => set("priority", e.target.value as Priority | "")}
                aria-describedby={describedBy}
                aria-invalid={invalid}
              >
                <option value="">Selecciona la prioridad…</option>
                {PRIORITIES.map((p) => (
                  <option key={p} value={p}>
                    {PRIORITY_LABEL[p]}
                  </option>
                ))}
              </select>
            )}
          </Field>

          <Field
            id="reference"
            label="Referencia externa (opcional)"
            error={errors.external_reference}
            hint={<CharCounter id="reference-count" value={values.reference} max={LIMITS.reference} />}
          >
            {(describedBy, invalid) => (
              <input
                id="reference"
                type="text"
                value={values.reference}
                onChange={(e) => set("reference", e.target.value)}
                aria-describedby={describedBy}
                aria-invalid={invalid}
              />
            )}
          </Field>

          {formError ? (
            <p className="error" role="alert">
              {formError}
            </p>
          ) : null}
          <button type="submit" disabled={busy} aria-busy={busy}>
            {busy ? "Creando…" : "Crear solicitud"}
          </button>
        </form>
      )}
    </section>
  );
}
