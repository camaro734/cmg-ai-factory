interface Props {
  params: Promise<{ project: string }>;
}

export default async function HistoryPage({ params }: Props) {
  const { project } = await params;

  return (
    <div className="sf-page">
      <div className="sf-page-header">
        <div>
          <h1 className="sf-page-title">Historial</h1>
          <p className="sf-page-subtitle">
            <code className="sf-code">/factory/{project}/history</code>
          </p>
        </div>
      </div>

      <div className="sf-soon-grid">
        <div className="sf-soon-card">
          <div className="sf-soon-icon">📜</div>
          <div className="sf-soon-title">Historial de ejecuciones</div>
          <div className="sf-soon-desc">
            Vista completa del historial de todas las ejecuciones de la fábrica para este proyecto,
            con filtros por estado, fecha y rama.
          </div>
          <span className="sf-soon-badge">Próximamente</span>
          <div className="sf-soon-endpoint">GET /api/v1/projects/{"{id}"}/history</div>
        </div>

        <div className="sf-soon-card">
          <div className="sf-soon-icon">📊</div>
          <div className="sf-soon-title">Estadísticas de pipeline</div>
          <div className="sf-soon-desc">
            Tasa de éxito, duración media, número de rondas de corrección por ejecución
            y evolución temporal.
          </div>
          <span className="sf-soon-badge">Próximamente</span>
          <div className="sf-soon-endpoint">GET /api/v1/projects/{"{id}"}/stats</div>
        </div>
      </div>
    </div>
  );
}
