"""Cifrado autenticado por flujo, con solo la biblioteca estándar.

### Por qué no usa `cryptography` (AES-GCM/Fernet)

Sería la elección obvia, y en cuanto el proyecto pueda regenerar
`backend/uv.lock` con `uv lock` debería migrarse a ella (AES-GCM es más rápido
y es el estándar de facto). No se añade aquí porque este cambio se produce sin
poder ejecutar gestores de paquetes ni comandos de construcción: `uv sync
--frozen` (ver CI) exige que `uv.lock` case exactamente con `pyproject.toml`, y
una dependencia nueva sin su entrada de lock rompe esa comprobación en el
primer commit. Añadir la dependencia y regenerar el lock queda para quien
revise este cambio con acceso a `uv`.

### La construcción

Un cifrado por flujo autenticado (Encrypt-then-MAC), construido enteramente
sobre HMAC-SHA256 (`hashlib`/`hmac`, biblioteca estándar):

1. Se deriva una clave de cifrado y una clave de autenticación a partir de la
   clave maestra y un nonce aleatorio de 16 bytes, cada una con su propia
   etiqueta (`_derive_key`). Nunca se reutiliza la clave maestra directamente.
2. El texto en claro se cifra con un flujo de bloques
   `HMAC-SHA256(clave_cifrado, nonce || contador)`, concatenados y truncados a
   la longitud del mensaje, en XOR con el texto — el mismo principio que un
   modo CTR, sustituyendo el cifrado de bloque por un PRF (HMAC-SHA256 es una
   PRF segura bajo el supuesto estándar de la criptografía basada en hash).
3. Se calcula un MAC sobre `datos_asociados || nonce || texto_cifrado` con la
   clave de autenticación (Encrypt-then-MAC): protege integridad e
   impide reordenar o mezclar blobs de distintos proveedores si
   `datos_asociados` incluye el identificador del proveedor.

El MAC se verifica ANTES de descifrar (`hmac.compare_digest`, tiempo
constante): un blob alterado nunca llega a producir un XOR con el texto.

Ninguna función de este módulo registra la clave maestra, la clave derivada
ni el texto en claro. Los mensajes de `CryptoError` son genéricos a propósito.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

NONCE_LENGTH = 16
MAC_LENGTH = 32
BLOCK_LENGTH = 32
FORMAT_VERSION = b"\x01"

_LABEL_ENCRYPTION = b"afa-credential-vault:enc"
_LABEL_AUTHENTICATION = b"afa-credential-vault:mac"


class CryptoError(Exception):
    """Fallo de cifrado, descifrado o verificación. Mensaje genérico a propósito:
    nunca indica si falló el formato, el MAC o la longitud, para no dar pistas
    a quien manipule un blob cifrado."""


def _derive_key(master_key: bytes, label: bytes, nonce: bytes) -> bytes:
    return hmac.new(master_key, label + nonce, hashlib.sha256).digest()


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    blocks = []
    counter = 0
    produced = 0
    while produced < length:
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        blocks.append(block)
        produced += BLOCK_LENGTH
        counter += 1
    return b"".join(blocks)[:length]


def _xor(data: bytes, keystream: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(data, keystream, strict=True))


def encrypt(master_key: bytes, plaintext: bytes, *, associated_data: bytes = b"") -> bytes:
    """Cifra `plaintext`. El resultado es autocontenido: versión + nonce +
    texto cifrado + MAC. `associated_data` se autentica pero no se cifra ni se
    guarda (quien descifra debe volver a aportarla, por ejemplo el
    `provider_id`)."""
    nonce = secrets.token_bytes(NONCE_LENGTH)
    enc_key = _derive_key(master_key, _LABEL_ENCRYPTION, nonce)
    mac_key = _derive_key(master_key, _LABEL_AUTHENTICATION, nonce)

    ciphertext = _xor(plaintext, _keystream(enc_key, nonce, len(plaintext)))
    mac = hmac.new(mac_key, associated_data + nonce + ciphertext, hashlib.sha256).digest()

    return FORMAT_VERSION + nonce + ciphertext + mac


def decrypt(master_key: bytes, blob: bytes, *, associated_data: bytes = b"") -> bytes:
    """Verifica el MAC y descifra. Lanza `CryptoError` si el blob está
    truncado, tiene una versión desconocida o el MAC no coincide."""
    minimum_length = len(FORMAT_VERSION) + NONCE_LENGTH + MAC_LENGTH
    if len(blob) < minimum_length or blob[:1] != FORMAT_VERSION:
        raise CryptoError("Blob cifrado inválido.")

    nonce = blob[1 : 1 + NONCE_LENGTH]
    ciphertext = blob[1 + NONCE_LENGTH : -MAC_LENGTH]
    received_mac = blob[-MAC_LENGTH:]

    mac_key = _derive_key(master_key, _LABEL_AUTHENTICATION, nonce)
    expected_mac = hmac.new(mac_key, associated_data + nonce + ciphertext, hashlib.sha256).digest()

    if not hmac.compare_digest(received_mac, expected_mac):
        raise CryptoError("Blob cifrado inválido.")

    enc_key = _derive_key(master_key, _LABEL_ENCRYPTION, nonce)
    return _xor(ciphertext, _keystream(enc_key, nonce, len(ciphertext)))
