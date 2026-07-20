export function formatDuration(durationMs: number | null): string {
  if (durationMs === null) {
    return "—";
  }
  if (durationMs < 1000) {
    return `${durationMs} ms`;
  }
  const seconds = durationMs / 1000;
  if (seconds < 60) {
    return `${seconds.toFixed(1)} s`;
  }
  const minutes = Math.floor(seconds / 60);
  const restSeconds = Math.round(seconds % 60);
  return `${minutes} min ${restSeconds} s`;
}

export function formatDateTime(value: string): string {
  return new Date(value).toLocaleString("es-ES");
}

export function formatTime(value: number): string {
  return new Date(value).toLocaleTimeString("es-ES");
}

/** Acorta un identificador largo a `inicio…final`, dejando el valor completo
 * disponible aparte (normalmente en un `title` para el tooltip nativo). */
export function truncateMiddle(value: string, keep = 6): string {
  if (value.length <= keep * 2 + 1) {
    return value;
  }
  return `${value.slice(0, keep)}…${value.slice(-keep)}`;
}
