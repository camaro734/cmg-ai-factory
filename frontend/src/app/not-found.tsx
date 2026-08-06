import Link from "next/link";

// 404 del App Router: sin este fichero, una ruta inexistente muestra la
// pantalla por defecto de Next en inglés.

export default function NotFound() {
  return (
    <div className="app-content">
      <section className="panel">
        <div className="panel__header">
          <h2>Página no encontrada</h2>
        </div>
        <p>La dirección no corresponde a ninguna pantalla de la fábrica.</p>
        <Link className="button" href="/">
          Volver al panel
        </Link>
      </section>
    </div>
  );
}
