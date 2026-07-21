import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderMarkdown } from "./markdown";

describe("renderMarkdown", () => {
  it("convierte títulos, listas, negrita y código en nodos React", () => {
    render(
      <div>
        {renderMarkdown(
          "# Resumen\n\nEl cambio es **seguro** y usa `api.getPipeline`.\n\n- Primer punto\n- Segundo punto",
        )}
      </div>,
    );

    expect(screen.getByRole("heading", { name: "Resumen" })).toBeInTheDocument();
    expect(screen.getByText("seguro").tagName).toBe("STRONG");
    expect(screen.getByText("api.getPipeline").tagName).toBe("CODE");

    const items = screen.getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual(["Primer punto", "Segundo punto"]);
  });

  it("no interpreta HTML embebido: lo trata como texto plano", () => {
    render(<div data-testid="out">{renderMarkdown("Texto <img src=x onerror=alert(1)> final")}</div>);

    const out = screen.getByTestId("out");
    // El HTML no se ejecuta ni se inyecta como elemento: sigue siendo texto.
    expect(out.querySelector("img")).toBeNull();
    expect(out.textContent).toContain("<img src=x onerror=alert(1)>");
  });
});
