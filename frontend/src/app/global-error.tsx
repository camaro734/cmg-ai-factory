"use client";

// Última red de seguridad: captura errores del propio layout raíz, donde
// `error.tsx` ya no aplica. Debe renderizar su <html> y <body> propios porque
// sustituye al layout entero. Sin estilos del sistema (globals.css podría no
// haberse cargado): estilos en línea mínimos y legibles.

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <html lang="es">
      <body
        style={{
          fontFamily: "system-ui, sans-serif",
          display: "grid",
          placeItems: "center",
          minHeight: "100vh",
          margin: 0,
        }}
      >
        <div role="alert" style={{ textAlign: "center", maxWidth: "28rem", padding: "1rem" }}>
          <h1 style={{ fontSize: "1.25rem" }}>CMG AI Factory no responde</h1>
          <p>
            La interfaz ha fallado al arrancar. Reintenta; si persiste, revisa
            los registros del servidor
            {error.digest ? ` (referencia ${error.digest})` : ""}.
          </p>
          <button
            type="button"
            onClick={reset}
            style={{ padding: "0.5rem 1.25rem", cursor: "pointer" }}
          >
            Reintentar
          </button>
        </div>
      </body>
    </html>
  );
}
