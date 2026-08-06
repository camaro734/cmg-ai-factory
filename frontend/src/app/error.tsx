"use client";

// Pantalla de error de segmento (App Router). Sin ella, una excepción no
// capturada en cualquier página cae en la pantalla por defecto de Next, en
// inglés y sin salida. El mensaje no muestra el error real: puede contener
// rutas o detalles internos; el detalle queda en la consola del servidor.

import { useEffect } from "react";

export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    // El digest permite correlacionar con el log del servidor sin exponer nada.
    console.error("Error no capturado en la interfaz", error.digest ?? error);
  }, [error]);

  return (
    <div className="app-content">
      <section className="panel" role="alert">
        <div className="panel__header">
          <h2>Algo ha fallado</h2>
        </div>
        <p>
          La página no se ha podido mostrar por un error inesperado. Puedes
          reintentarlo; si persiste, revisa el estado del backend o consulta los
          registros del servidor{error.digest ? ` (referencia ${error.digest})` : ""}.
        </p>
        <button className="button" type="button" onClick={reset}>
          Reintentar
        </button>
      </section>
    </div>
  );
}
