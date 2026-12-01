export function Loading({ text = "Cargando…" }: { text?: string }) {
  return (
    <p className="muted" role="status" aria-live="polite">
      {text}
    </p>
  );
}
