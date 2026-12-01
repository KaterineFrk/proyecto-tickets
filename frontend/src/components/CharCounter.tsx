import { textLength } from "../lib/text";

export function CharCounter({ id, value, max }: { id: string; value: string; max: number }) {
  const length = textLength(value);
  return (
    <span id={id} className={`counter${length > max ? " over" : ""}`} aria-live="polite">
      {length}/{max}
    </span>
  );
}
