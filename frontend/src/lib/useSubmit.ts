import { useCallback, useRef, useState } from "react";

/**
 * Evita envíos duplicados (alcance.md:81, :83). El ref bloquea antes de que React vuelva a
 * renderizar, así un doble clic rápido no envía dos veces; `busy` desactiva el botón.
 */
export function useSubmit(): {
  busy: boolean;
  run: <T>(action: () => Promise<T>) => Promise<T | undefined>;
} {
  const lock = useRef(false);
  const [busy, setBusy] = useState(false);

  const run = useCallback(async <T,>(action: () => Promise<T>): Promise<T | undefined> => {
    if (lock.current) return undefined;
    lock.current = true;
    setBusy(true);
    try {
      return await action();
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }, []);

  return { busy, run };
}
