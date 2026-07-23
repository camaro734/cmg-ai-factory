import { api } from "@/lib/api/client";
import type { ProjectActivityItem } from "@/types/api";

interface Props {
  params: Promise<{ project: string }>;
}

const STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  succeeded: { label: "Completada", cls: "sf-badge-ok" },
  failed: { label: "Error", cls: "sf-badge-err" },
  running: { label: "En curso", cls: "sf-badge-running" },
  pending_approval: { label: "Pendiente", cls: "sf-badge-neutral" },
  prepared: { label: "Preparada", cls: "sf-badge-neutral" },
  cancelled: { label: "Cancelada", cls: "sf-badge-neutral" },
};

function StatusBadge({ status }: { status: string }) {
  const s = STATUS_LABELS[status] ?? { label: status, cls: "sf-badge-neutral" };
  return <span className={s.cls}>{s.label}</span>;
}

export default async function LogsPage({ params }: Props) {
  const { project } = await params;

  let executions: ProjectActivityItem[] = [];
  let error: string | null = null;

  try {
    executions = (await api.getProjectActivity(project)).executions;
  } catch {
    error = "No se ha podido cargar la actividad reciente.";
  }

  return (
    <div className="sf-page">
      <div className="sf-page-header">
        <div>
          <h1 className="sf-page-title">Logs · Actividad reciente</h1>
          <p className="sf-page-subtitle">
            <code className="sf-code">/factory/{project}/logs</code>
            {!error && ` · ${executions.length} ejecuciones`}
          </p>
        </div>
      </div>

      {error && (
        <div className="alert alert--error" role="alert">
          {error}
        </div>
      )}

      {!error && executions.length === 0 && (
        <div className="sf-empty-state">
          <div className="sf-empty-icon">📋</div>
          <p className="sf-empty-text">No hay actividad registrada para este proyecto todavía.</p>
        </div>
      )}

      {!error && executions.length > 0 && (
        <div className="sf-list">
          {executions.map((exec) => (
            <article key={exec.execution_id} className="sf-list-item">
              <div className="sf-list-item-header">
                <StatusBadge status={exec.status} />
                <code className="sf-code-sm">{exec.branch}</code>
              </div>
              <div className="sf-list-item-meta">
                <span className="sf-meta-id">{exec.execution_id.slice(0, 12)}…</span>
                <span className="sf-meta-date">
                  {new Date(exec.updated_at).toLocaleDateString("es-ES", {
                    day: "2-digit",
                    month: "short",
                    year: "numeric",
                    hour: "2-digit",
                    minute: "2-digit",
                  })}
                </span>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
