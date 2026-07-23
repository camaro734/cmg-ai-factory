import { api } from "@/lib/api/client";
import type { ProjectVerification } from "@/types/api";

interface Props {
  params: Promise<{ project: string }>;
}

function StatusBadge({ status }: { status: string }) {
  if (status === "succeeded") {
    return <span className="sf-badge-ok">✓ OK</span>;
  }
  if (status === "failed") {
    return <span className="sf-badge-err">✗ Error</span>;
  }
  return <span className="sf-badge-neutral">{status}</span>;
}

export default async function ChecksPage({ params }: Props) {
  const { project } = await params;

  let verifications: ProjectVerification[] = [];
  let pipelineId: string | null = null;
  let updatedAt: string | null = null;
  let error: string | null = null;

  try {
    const data = await api.getProjectChecks(project);
    pipelineId = data.pipeline_execution_id;
    updatedAt = data.updated_at;
    verifications = data.verifications.filter(
      (v) => v.name === "lint" || v.name === "typecheck" || v.name === "check"
    );
  } catch {
    error = "No se han podido cargar los resultados del linter.";
  }

  return (
    <div className="sf-page">
      <div className="sf-page-header">
        <div>
          <h1 className="sf-page-title">Linter / Tipos</h1>
          <p className="sf-page-subtitle">
            <code className="sf-code">/factory/{project}/checks</code>
            {updatedAt && (
              <>
                {" · Actualizado "}
                {new Date(updatedAt).toLocaleDateString("es-ES", {
                  day: "2-digit",
                  month: "short",
                  hour: "2-digit",
                  minute: "2-digit",
                })}
              </>
            )}
          </p>
        </div>
      </div>

      {error && (
        <div className="alert alert--error" role="alert">
          {error}
        </div>
      )}

      {!error && !pipelineId && (
        <div className="sf-empty-state">
          <div className="sf-empty-icon">🔍</div>
          <p className="sf-empty-text">No hay ejecuciones de pipeline registradas para este proyecto todavía.</p>
        </div>
      )}

      {!error && pipelineId && verifications.length === 0 && (
        <div className="sf-empty-state">
          <div className="sf-empty-icon">🔍</div>
          <p className="sf-empty-text">No hay resultados de linter/typecheck en el último pipeline.</p>
        </div>
      )}

      {!error && verifications.length > 0 && (
        <div className="sf-checks-panel">
          <div className="sf-checks-header">
            Resultados del pipeline{" "}
            <code className="sf-code-sm">{pipelineId?.slice(0, 8)}</code>
          </div>
          <div className="sf-checks-list">
            {verifications.map((v, i) => (
              <div key={i} className="sf-check-row">
                <span className="sf-check-name">{v.name}</span>
                <StatusBadge status={v.status} />
                {v.exit_code !== null && (
                  <span className="sf-check-exit">exit {v.exit_code}</span>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
