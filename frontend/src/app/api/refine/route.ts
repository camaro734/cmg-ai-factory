import { NextResponse } from "next/server";

import { api } from "@/lib/api/client";
import type { RefinementAnswer } from "@/types/api";

export async function POST(request: Request) {
  try {
    const body = (await request.json()) as {
      description?: string;
      project_hint?: string;
      answers?: RefinementAnswer[];
    };

    const description = body.description?.trim();
    const projectHint = body.project_hint?.trim();

    if (!description || !projectHint) {
      return NextResponse.json(
        { error: "Debes indicar el proyecto y describir la tarea." },
        { status: 400 },
      );
    }

    const answers = (body.answers ?? [])
      .map((answer) => ({
        question: answer.question?.trim() ?? "",
        answer: answer.answer?.trim() ?? "",
      }))
      .filter((answer) => answer.question && answer.answer);

    const result = await api.refineRequest({
      description,
      project_hint: projectHint,
      answers,
    });

    return NextResponse.json(result);
  } catch {
    // El refinamiento nunca debe bloquear la planificación: ante cualquier fallo
    // el cliente sigue a planificar directo. Se devuelve un 502 discreto y el
    // planificador lo degrada igual que un "unavailable".
    return NextResponse.json(
      { error: "No se ha podido refinar la petición." },
      { status: 502 },
    );
  }
}
