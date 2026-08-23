"""Motor de referencia (Python) del auditor WPA/WPA2.

Implementación de referencia, validada con vectores conocidos, de la misma
lógica que usa la app iOS. Sirve para:

  - responder "¿en cuánto tiempo se descifra?" (estimate)
  - inspeccionar un handshake capturado (info)
  - ejecutar un ataque de diccionario offline sobre tu propia red (crack)

USO EXCLUSIVO EN REDES PROPIAS O CON AUTORIZACIÓN EXPLÍCITA POR ESCRITO.
"""

from .estimate import (
    CHARSETS,
    RIGS,
    Estimate,
    estimate_bruteforce,
    estimate_dictionary,
    humanize_seconds,
)
from .wpa_crypto import Handshake, derive_pmk, derive_ptk

__all__ = [
    "CHARSETS",
    "RIGS",
    "Estimate",
    "estimate_bruteforce",
    "estimate_dictionary",
    "humanize_seconds",
    "Handshake",
    "derive_pmk",
    "derive_ptk",
]
