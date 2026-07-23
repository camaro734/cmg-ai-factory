import { api } from "@/lib/api/client";
import type { ProjectPullRequest } from "@/types/api";

interface Props {
  params: Promise<{ project: string }>;
}

export default async function PullsPage({ params }: Props) {
  const { project } = await params;

  let pulls: ProjectPullRequest[] = [];
  let error: string | null = null;
  try {
    pulls = (await api.getProjectPulls(project)).pull_requests;
  } catch {
    error = "No se han podido cargar los Pull Requests.";
  }

  return (
    <div className="sf-page">
      <div className="sf-page-header">
        <div>
          <h1 className="sf-page-title">Pull Requests</h1>
          <p className="sf-page-subtitle">
            <code className="sf-code">/factory/{project}/pulls</code>
            {!error && ` · ${pulls.length} PRs abiertos por la fábrica`}
          </p>
        </div>
      </div>

      {error && (
        <div className="alert alert--error" role="alert">
          {error}
        </div>
      )}

      {!error && pulls.length === 0 && (
        <div className="sf-empty-state">
          <div className="sf-empty-icon">🔀</div>
          <p className="sf-empty-text">No hay Pull Requests registrados para este proyecto todavía.</p>
        </div>
      )}

      {!error && pulls.length > 0 && (
        <div className="sf-list">
          {pulls.map((pr) => (
            <article key={pr.number} className="sf-list-item">
              <div className="sf-list-item-header">
                <span className="sf-pr-number">#{pr.number}</span>
                <span className="sf-pr-title">{pr.title}</span>
              </div>
              <div className="sf-list-item-meta">
                <code className="sf-code-sm">{pr.branch}</code>
                {pr.opened_at && (
                  <span className="sf-meta-date">
                    {new Date(pr.opened_at).toLocaleDateString("es-ES", {
                      day: "2-digit",
                      month: "short",
                      year: "numeric",
                    })}
                  </span>
                )}
              </div>
              <div className="sf-list-item-footer">
                <a
                  href={pr.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="sf-btn-sm"
                >
                  Ver en GitHub →
                </a>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
