// Límites del alcance (alcance.md:19-28), contados como la API: tras recortar espacios
// extremos y por caracteres (puntos de código), no por unidades UTF-16. Así un emoji cuenta
// 1, igual que en Python.

export const LIMITS = {
  title: 120,
  description: 4000,
  reference: 200,
  note: 4000,
  resolution: 4000,
} as const;

export function textLength(value: string): number {
  return Array.from(value.trim()).length;
}

/** null si cumple; si no, el mensaje para mostrar bajo el campo. */
export function lengthError(value: string, label: string, max: number, min = 1): string | null {
  const length = textLength(value);
  if (length < min) return `${label} es obligatorio.`;
  if (length > max) return `${label} admite como máximo ${max} caracteres (tiene ${length}).`;
  return null;
}
