import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { CreateProjectRequest } from "@/types/api";

/**
 * Creación de proyectos nuevos desde cero: genera un workspace vacío (y, si el
 * cofre tiene sesión, un repositorio remoto) y persiste el registro de la
 * creación. Reenvía al backend, que impone las reglas duras (slug único,
 * comandos sin metacaracteres de shell, capacidades con su prerrequisito);
 * esta ruta solo transporta y traduce los errores.
 */
export async function POST(request: Request) {
  let body: CreateProjectRequest;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Petición no válida." }, { status: 400 });
  }

  if (!body.slug?.trim() || !body.name?.trim() || !body.stack) {
    return NextResponse.json(
      { error: "Faltan el identificador, el nombre o el stack del proyecto." },
      { status: 400 },
    );
  }

  try {
    const project = await api.createProject(body);
    return NextResponse.json(project, { status: 201 });
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido crear el proyecto." },
        { status: caught.status },
      );
    }
    return NextResponse.json({ error: "No se ha podido crear el proyecto." }, { status: 500 });
  }
}
