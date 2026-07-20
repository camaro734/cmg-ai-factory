"""Decodificación de la clave maestra de cifrado.

Separado de `core/config.py` porque el ajuste solo guarda el `SecretStr` tal
cual (para poder validarlo al arrancar sin decodificarlo dos veces); esta
función es la única que lo convierte en los bytes que de verdad usa
`symmetric_crypto`.
"""

from __future__ import annotations

import base64

from pydantic import SecretStr


def decode_master_key(value: SecretStr) -> bytes:
    raw = value.get_secret_value()
    return base64.urlsafe_b64decode(raw.encode("ascii") + b"=" * (-len(raw) % 4))
