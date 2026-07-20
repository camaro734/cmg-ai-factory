import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { AIProvider, UpdateAIProviderSettingsRequest } from "@/types/api";

/**
 * Guarda la configuración no secreta de un proveedor de IA (administración).
 *
 * Solo reenvía al backend los campos de `UpdateAIProviderSettingsRequest`: sin
 * credencial, tal y como exige el backend (ver `SetAIProviderCredentialRequest`,
 * que es un endpoint distinto y queda fuera de esta fase).
 */
export async function PUT(
  request: Request,
  { params }: { params: Promise<{ providerId: string }> },
) {
  const { providerId } = await params;

  let body: Partial<UpdateAIProviderSettingsRequest>;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Petición no válida." }, { status: 400 });
  }

  if (typeof body.display_name !== "string") {
    return NextResponse.json(
      { error: "Falta el nombre visible del proveedor." },
      { status: 400 },
    );
  }

  const payload: UpdateAIProviderSettingsRequest = {
    enabled: Boolean(body.enabled),
    display_name: body.display_name,
    base_url: body.base_url ?? null,
    default_model: body.default_model ?? null,
    default_voice_id: body.default_voice_id ?? null,
    default_voice_model: body.default_voice_model ?? null,
    timeout_seconds: Number(body.timeout_seconds),
    max_retries: Number(body.max_retries),
  };

  try {
    const settings: AIProvider = await api.updateAIProviderSettings(providerId, payload);
    return NextResponse.json(settings);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido guardar la configuración." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se ha podido guardar la configuración." },
      { status: 500 },
    );
  }
}
