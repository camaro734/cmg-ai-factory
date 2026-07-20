/** Duración transcurrida de una ejecución en segundo plano: usa `duration_ms`
 * si ya está cerrada, o la diferencia hasta ahora si sigue en marcha. */
export function elapsedMs(status: {
  duration_ms: number | null;
  started_at: string | null;
  finished_at: string | null;
}): number | null {
  if (status.duration_ms !== null) {
    return status.duration_ms;
  }
  if (!status.started_at) {
    return null;
  }
  const start = new Date(status.started_at).getTime();
  const end = status.finished_at ? new Date(status.finished_at).getTime() : Date.now();
  return Math.max(0, end - start);
}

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
