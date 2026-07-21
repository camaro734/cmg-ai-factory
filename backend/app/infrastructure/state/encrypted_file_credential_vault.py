"""Cofre de credenciales de Proveedores de IA: un fichero cifrado por proveedor.

Mismo criterio de almacenamiento que el resto de registros de la fábrica
(`JsonWorkspaceRegistry` y compañía): un fichero por entidad, escritura
atómica (temporal en el mismo directorio + `os.replace`), directorio a 0700 y
fichero a 0600. La diferencia es que aquí el contenido sensible —la
credencial— nunca se escribe en claro: se cifra con `symmetric_crypto` antes
de tocar disco, con la clave maestra de `Settings.credentials_master_key`
(nunca la clave maestra del entorno de este proceso; la aporta quien
construye este adaptador en `app/main.py`).

Lo único que se guarda sin cifrar son dos metadatos no sensibles: la fecha de
actualización (para mostrar "actualizada por última vez el...") y una PISTA con
los últimos caracteres de la credencial (para que un administrador distinga qué
clave hay guardada sin poder reconstruirla). Guardarlos en claro evita descifrar
solo para leer una fecha o una pista; el valor completo sigue viviendo cifrado.
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from app.core.logging import get_logger
from app.domain.entities.ai_provider import AIProviderId
from app.domain.ports.credential_vault import (
    CredentialMetadata,
    CredentialVault,
    CredentialVaultError,
)
from app.infrastructure.security import symmetric_crypto

logger = get_logger(__name__)

MANAGED_BY = "cmg-ai-factory"
# Versión 2: añade la pista en claro (`credential_hint`). Los registros v1 se
# leen igual — la pista sale `None`— porque `metadata` la lee con `.get`.
RECORD_VERSION = 2

# Cuántos caracteres finales de la credencial se guardan como pista. Cuatro es
# suficiente para reconocer una clave y demasiado poco para reconstruirla.
HINT_LENGTH = 4

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


class EncryptedFileCredentialVault(CredentialVault):
    def __init__(self, root: Path, *, master_key: bytes) -> None:
        # El directorio NO se crea aquí: construir la aplicación no debe tener
        # efectos en el disco. Se crea al primer guardado.
        self._root = root
        self._master_key = master_key

    def store(self, provider_id: AIProviderId, secret: str, *, now: datetime) -> None:
        if not secret.strip():
            raise CredentialVaultError("La credencial no puede estar vacía.")

        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)

        ciphertext = symmetric_crypto.encrypt(
            self._master_key,
            secret.encode("utf-8"),
            associated_data=self._associated_data(provider_id),
        )

        contenido = json.dumps(
            {
                "managed_by": MANAGED_BY,
                "version": RECORD_VERSION,
                "provider_id": provider_id.value,
                "updated_at": now.isoformat(),
                # Pista NO sensible: los últimos caracteres de la credencial. La
                # credencial ya viene sin espacios de borde (la valida el schema),
                # pero se recorta aquí también por si esta capa se usa directa.
                "credential_hint": secret.strip()[-HINT_LENGTH:],
                "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
            },
            indent=2,
            ensure_ascii=False,
        )

        descriptor, temporal = tempfile.mkstemp(dir=self._root, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                fichero.write(contenido)
                fichero.flush()
                os.fsync(fichero.fileno())
            os.chmod(temporal, FILE_MODE)
            os.replace(temporal, self._path_for(provider_id))
        except BaseException:
            Path(temporal).unlink(missing_ok=True)
            raise

    def read(self, provider_id: AIProviderId) -> str | None:
        registro = self._load(provider_id)
        if registro is None:
            return None

        try:
            encoded_ciphertext = registro.get("ciphertext")
            if not isinstance(encoded_ciphertext, str):
                raise ValueError("Ciphertext inválido")

            ciphertext = base64.b64decode(encoded_ciphertext)
            plaintext = symmetric_crypto.decrypt(
                self._master_key,
                ciphertext,
                associated_data=self._associated_data(provider_id),
            )
        except (symmetric_crypto.CryptoError, KeyError, ValueError):
            # Un fichero cifrado ilegible se trata como "sin credencial", nunca
            # como un 500: no hay nada más que hacer con él salvo sustituirlo.
            logger.warning("credencial_de_proveedor_ilegible", provider_id=provider_id.value)
            return None

        return plaintext.decode("utf-8")

    def metadata(self, provider_id: AIProviderId) -> CredentialMetadata:
        registro = self._load(provider_id)
        if registro is None:
            return CredentialMetadata(has_credential=False, updated_at=None, hint=None)

        hint = registro.get("credential_hint")
        return CredentialMetadata(
            has_credential=True,
            updated_at=datetime.fromisoformat(str(registro["updated_at"])),
            hint=str(hint) if isinstance(hint, str) else None,
        )

    def delete(self, provider_id: AIProviderId) -> None:
        self._path_for(provider_id).unlink(missing_ok=True)

    # --- Interno ------------------------------------------------------------

    @staticmethod
    def _associated_data(provider_id: AIProviderId) -> bytes:
        return provider_id.value.encode("utf-8")

    def _path_for(self, provider_id: AIProviderId) -> Path:
        # AIProviderId es un StrEnum cerrado: su valor no puede llevar barras
        # ni puntos, así que no puede escapar del directorio.
        return self._root / f"{provider_id.value}.json"

    def _load(self, provider_id: AIProviderId) -> dict[str, object] | None:
        try:
            datos = json.loads(self._path_for(provider_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            logger.warning("registro_de_credencial_ilegible", provider_id=provider_id.value)
            return None

        if not isinstance(datos, dict) or datos.get("managed_by") != MANAGED_BY:
            logger.warning("registro_de_credencial_ajeno", provider_id=provider_id.value)
            return None

        return datos
