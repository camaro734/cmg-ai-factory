"""Núcleo criptográfico de WPA/WPA2-PSK.

Este módulo implementa, con la librería estándar de Python, la derivación de
claves del protocolo de seguridad de WiFi personal (WPA/WPA2-PSK) y la
verificación del MIC del *4-way handshake*. Es la parte que de verdad "descifra"
una contraseña: dada una candidata, comprueba si reproduce el MIC capturado.

Todo lo que hay aquí es criptografía pública y bien documentada (IEEE 802.11i):

    PMK  = PBKDF2-HMAC-SHA1(passphrase, ssid, 4096, 32)
    PTK  = PRF-384/512(PMK, "Pairwise key expansion",
                       min(AA,SPA)||max(AA,SPA)||min(ANonce,SNonce)||max(...))
    KCK  = PTK[0:16]
    MIC  = HMAC-MD5 (WPA v1) o HMAC-SHA1 (WPA2 v2) del marco EAPOL con el MIC a 0

El coste de probar una contraseña está dominado por las 4096 iteraciones de
PBKDF2, deliberadamente lento. Por eso auditar WPA2 es un ataque de diccionario
offline: no hay atajo matemático, solo probar candidatas.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass


# Iteraciones fijadas por el estándar para WPA/WPA2-PSK.
PBKDF2_ITERATIONS = 4096
PMK_LEN = 32


def derive_pmk(passphrase: str, ssid: str) -> bytes:
    """Deriva la Pairwise Master Key a partir de la contraseña y el SSID.

    Esta es la operación cara (4096 iteraciones de HMAC-SHA1) que marca el ritmo
    de cualquier ataque de diccionario contra WPA2.
    """
    return hashlib.pbkdf2_hmac(
        "sha1",
        passphrase.encode("utf-8"),
        ssid.encode("utf-8"),
        PBKDF2_ITERATIONS,
        PMK_LEN,
    )


def _prf(key: bytes, label: bytes, data: bytes, nbytes: int) -> bytes:
    """PRF de IEEE 802.11i basada en HMAC-SHA1.

    Concatena bloques HMAC-SHA1(key, label || 0x00 || data || i) hasta reunir
    los bytes pedidos.
    """
    result = b""
    i = 0
    while len(result) < nbytes:
        result += hmac.new(
            key, label + b"\x00" + data + bytes([i]), hashlib.sha1
        ).digest()
        i += 1
    return result[:nbytes]


def derive_ptk(
    pmk: bytes,
    ap_mac: bytes,
    client_mac: bytes,
    anonce: bytes,
    snonce: bytes,
    ptk_len: int = 48,
) -> bytes:
    """Deriva la Pairwise Transient Key a partir de la PMK y los nonces.

    El material de entrada ordena MACs y nonces con min()/max() para que ambos
    extremos calculen la misma PTK sin depender de quién es quién.
    """
    data = (
        min(ap_mac, client_mac)
        + max(ap_mac, client_mac)
        + min(anonce, snonce)
        + max(anonce, snonce)
    )
    return _prf(pmk, b"Pairwise key expansion", data, ptk_len)


def compute_mic(kck: bytes, eapol_frame: bytes, key_version: int) -> bytes:
    """Calcula el MIC de un marco EAPOL-Key con el campo MIC ya puesto a cero.

    key_version se toma de los 3 bits bajos de Key Information:
      1 -> WPA (TKIP): HMAC-MD5
      2 -> WPA2 (CCMP): HMAC-SHA1 truncado a 16 bytes
    La versión 3 (AES-CMAC, 802.11w) no está soportada.
    """
    if key_version == 1:
        digest = hmac.new(kck, eapol_frame, hashlib.md5).digest()
    elif key_version == 2:
        digest = hmac.new(kck, eapol_frame, hashlib.sha1).digest()
    else:
        raise ValueError(
            f"Versión de clave {key_version} no soportada "
            "(solo WPA v1/HMAC-MD5 y WPA2 v2/HMAC-SHA1)."
        )
    return digest[:16]


@dataclass(frozen=True)
class Handshake:
    """Datos mínimos de un 4-way handshake necesarios para auditar la clave."""

    ssid: str
    ap_mac: bytes
    client_mac: bytes
    anonce: bytes
    snonce: bytes
    key_version: int
    # Marco EAPOL-Key del mensaje 2 (o 3/4) con el campo MIC PUESTO A CERO.
    eapol_frame: bytes
    # MIC capturado que hay que reproducir.
    mic: bytes

    def matches(self, passphrase: str) -> bool:
        """True si la contraseña reproduce el MIC capturado."""
        pmk = derive_pmk(passphrase, self.ssid)
        return self.matches_pmk(pmk)

    def matches_pmk(self, pmk: bytes) -> bool:
        """Igual que matches(), pero reutilizando una PMK ya derivada.

        Útil cuando el SSID no cambia: la PMK depende de (contraseña, SSID), así
        que para una lista de contraseñas cada una necesita su propia PMK, pero
        este método permite separar la fase cara (PBKDF2) de la barata.
        """
        ptk = derive_ptk(
            pmk, self.ap_mac, self.client_mac, self.anonce, self.snonce
        )
        kck = ptk[:16]
        candidate = compute_mic(kck, self.eapol_frame, self.key_version)
        return hmac.compare_digest(candidate, self.mic)
