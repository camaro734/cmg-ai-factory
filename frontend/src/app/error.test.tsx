import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import Error from "./error";
import NotFound from "./not-found";

describe("pantalla de error de segmento", () => {
  it("no muestra el mensaje del error real y ofrece reintentar", () => {
    const reset = vi.fn();
    render(
      <Error
        error={Object.assign(new globalThis.Error("ruta /interna/secreta"), {
          digest: "abc123",
        })}
        reset={reset}
      />,
    );

    // El texto del error real (que puede llevar rutas internas) no se pinta.
    expect(screen.queryByText(/interna\/secreta/)).toBeNull();
    // La referencia sí, para correlacionar con el log del servidor.
    expect(screen.getByText(/abc123/)).toBeDefined();

    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(reset).toHaveBeenCalledTimes(1);
  });
});

describe("pantalla 404", () => {
  it("ofrece volver al panel", () => {
    render(<NotFound />);
    expect(screen.getByText("Página no encontrada")).toBeDefined();
    expect(screen.getByRole("link", { name: "Volver al panel" })).toBeDefined();
  });
});
