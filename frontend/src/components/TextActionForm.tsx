import { useState } from "react";
import type { FormEvent } from "react";

import { ApiError } from "../api/client";
import { errorMessage } from "../lib/errors";
import { lengthError } from "../lib/text";
import { CharCounter } from "./CharCounter";

interface Props {
  id: string;
  label: string;
  /** Nombre del campo en la API, para asociar un 422 (`details[].campo`). */
  apiField: string;
  max: number;
  submitLabel: string;
  busyLabel: string;
  busy: boolean;
  /** Pregunta de confirmación antes de enviar (p. ej. al resolver). */
  confirmText?: string;
  /**
   * Envía el texto ya recortado. Devuelve false si no se envió porque otra acción de la
   * solicitud sigue en curso; lanza ApiError si la API lo rechaza.
   */
  onSubmit: (text: string) => Promise<boolean>;
}

/** Formulario de una sola caja de texto (nota de avance o comentario de resolución). */
export function TextActionForm(props: Props) {
  const { id, label, apiField, max, submitLabel, busyLabel, busy, confirmText, onSubmit } = props;
  const [value, setValue] = useState("");
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const errorId = `${id}-error`;
  const counterId = `${id}-counter`;
  const formErrorId = `${id}-form-error`;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setFormError(null);
    const invalid = lengthError(value, label, max);
    setFieldError(invalid);
    if (invalid) return;
    if (confirmText && !window.confirm(confirmText)) return;
    try {
      if (await onSubmit(value.trim())) setValue("");
    } catch (err) {
      // La página muestra los demás errores; aquí solo llegan los del campo (422 y 413).
      if (err instanceof ApiError && err.status === 413) {
        setFieldError(errorMessage(err));
      } else if (err instanceof ApiError && err.status === 422 && err.details.some((d) => d.campo === apiField)) {
        setFieldError(`${label} debe tener entre 1 y ${max} caracteres, sin contar espacios extremos.`);
      } else {
        setFormError(errorMessage(err));
      }
    }
  }

  return (
    <form onSubmit={(e) => void submit(e)} className="action-form" noValidate>
      <label htmlFor={id}>{label}</label>
      <textarea
        id={id}
        rows={4}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        aria-invalid={fieldError ? true : undefined}
        aria-describedby={[counterId, fieldError ? errorId : null].filter(Boolean).join(" ")}
      />
      <div className="field-foot">
        {fieldError ? (
          <span id={errorId} className="field-error">
            {fieldError}
          </span>
        ) : (
          <span />
        )}
        <CharCounter id={counterId} value={value} max={max} />
      </div>
      {formError ? (
        <p id={formErrorId} className="error" role="alert">
          {formError}
        </p>
      ) : null}
      <button type="submit" disabled={busy} aria-busy={busy}>
        {busy ? busyLabel : submitLabel}
      </button>
    </form>
  );
}
