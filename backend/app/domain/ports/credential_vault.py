"""Puerto del cofre de credenciales de Proveedores de IA.

Única vía para guardar, leer, rotar y borrar la credencial de un proveedor.
Ningún caso de uso ni endpoint debe cifrar, descifrar o tocar disco por su
cuenta: todo pasa por aquí.

Contrato de exposición, deliberado:

- `store` y `delete` son las únicas operaciones que puede pedir un
  administrador desde la API. Nunca hay un "leer y mostrar": la credencial no
  vuelve al navegador bajo ningún concepto (ver ADR correspondiente).
- `read` existe solo para que la plataforma la use puertas adentro —probar la
  conexión con el proveedor—. Ningún schema de la API expone lo que devuelve.
- `has`, `updated_at` y `hint` son metadatos no sensibles: permiten a la
  interfaz mostrar "configurada" / "no configurada", cuándo se guardó por
  última vez y una pista de qué credencial es (los últimos caracteres), sin
  revelar el valor.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from app.domain.entities.ai_provider import AIProviderId


class CredentialVaultError(Exception):
    """El cofre no ha podido completar la operación.

    El mensaje nunca incluye la credencial ni detalles de cifrado; solo lo que
    puede mostrarse a un administrador (por ejemplo, "no configurado").
    """


@dataclass(frozen=True, slots=True)
class CredentialMetadata:
    has_credential: bool
    updated_at: datetime | None
    # Pista NO sensible: los últimos caracteres de la credencial guardada, para
    # que la interfaz permita distinguir "¿es esta la clave que creo?" sin
    # revelar el valor. `None` cuando no hay credencial (o el registro es
    # anterior a que se guardara la pista).
    hint: str | None = None


class CredentialVault(ABC):
    @abstractmethod
    def store(self, provider_id: AIProviderId, secret: str, *, now: datetime) -> None:
        """Cifra y guarda `secret`, sustituyendo cualquier valor anterior (rotación)."""

    @abstractmethod
    def read(self, provider_id: AIProviderId) -> str | None:
        """Descifra la credencial para uso interno (probar conexión). Nunca se
        expone a través de la API: quien llama a esto es el propio backend."""

    @abstractmethod
    def metadata(self, provider_id: AIProviderId) -> CredentialMetadata: ...

    @abstractmethod
    def delete(self, provider_id: AIProviderId) -> None:
        """Desactiva/retira la credencial. Idempotente: borrar lo que no existe no falla."""
