"""Cifrado autenticado del cofre de credenciales, sobre AES-256-GCM.

### La construcción

1. La clave AES de 256 bits se deriva de la clave maestra con
   HMAC-SHA256 y una etiqueta fija (`_aes_key`). Nunca se usa la clave
   maestra directamente, y así cualquier longitud de clave maestra decodificada
   produce una clave AES válida.
2. Cada blob se cifra con AES-GCM y un nonce aleatorio de 96 bits (el tamaño
   recomendado por NIST SP 800-38D). GCM autentica además `associated_data`,
   que no se cifra ni se guarda: quien descifra debe volver a aportarla (por
   ejemplo el `provider_id`), lo que impide reutilizar el blob de un proveedor
   en otro.
3. El resultado es autocontenido: versión + nonce + texto cifrado con la
   etiqueta GCM al final.

### El formato heredado (versión 1)

Antes de poder regenerar `uv.lock`, el cofre usó un cifrado por flujo
Encrypt-then-MAC construido sobre HMAC-SHA256 con solo la biblioteca estándar.
Los blobs de esa época siguen en disco, así que `decrypt` conserva esa ruta
de solo lectura (`_decrypt_v1`); `encrypt` ya solo produce el formato 2. Un
blob v1 se reescribe como v2 la siguiente vez que se guarde su credencial.

Ninguna función de este módulo registra la clave maestra, la clave derivada
ni el texto en claro. Los mensajes de `CryptoError` son genéricos a propósito.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

FORMAT_VERSION = b"\x02"
NONCE_LENGTH = 12
TAG_LENGTH = 16

_LABEL_AES_KEY = b"afa-credential-vault:aes-gcm"

# --- Formato heredado (versión 1), solo descifrado -------------------------

LEGACY_FORMAT_VERSION = b"\x01"
LEGACY_NONCE_LENGTH = 16
LEGACY_MAC_LENGTH = 32
_LEGACY_BLOCK_LENGTH = 32
_LEGACY_LABEL_ENCRYPTION = b"afa-credential-vault:enc"
_LEGACY_LABEL_AUTHENTICATION = b"afa-credential-vault:mac"


class CryptoError(Exception):
    """Fallo de cifrado, descifrado o verificación. Mensaje genérico a propósito:
    nunca indica si falló el formato, el MAC o la longitud, para no dar pistas
    a quien manipule un blob cifrado."""


def _aes_key(master_key: bytes) -> bytes:
    return hmac.new(master_key, _LABEL_AES_KEY, hashlib.sha256).digest()


def encrypt(master_key: bytes, plaintext: bytes, *, associated_data: bytes = b"") -> bytes:
    """Cifra `plaintext` con AES-256-GCM. El resultado es autocontenido:
    versión + nonce + texto cifrado (con la etiqueta GCM incluida).
    `associated_data` se autentica pero no se cifra ni se guarda."""
    nonce = secrets.token_bytes(NONCE_LENGTH)
    ciphertext = AESGCM(_aes_key(master_key)).encrypt(nonce, plaintext, associated_data)
    return FORMAT_VERSION + nonce + ciphertext


def decrypt(master_key: bytes, blob: bytes, *, associated_data: bytes = b"") -> bytes:
    """Verifica la autenticidad y descifra. Acepta el formato actual (2) y el
    heredado (1). Lanza `CryptoError` si el blob está truncado, tiene una
    versión desconocida o la verificación falla."""
    if blob[:1] == FORMAT_VERSION:
        return _decrypt_v2(master_key, blob, associated_data)
    if blob[:1] == LEGACY_FORMAT_VERSION:
        return _decrypt_v1(master_key, blob, associated_data)
    raise CryptoError("Blob cifrado inválido.")


def _decrypt_v2(master_key: bytes, blob: bytes, associated_data: bytes) -> bytes:
    minimum_length = len(FORMAT_VERSION) + NONCE_LENGTH + TAG_LENGTH
    if len(blob) < minimum_length:
        raise CryptoError("Blob cifrado inválido.")

    nonce = blob[1 : 1 + NONCE_LENGTH]
    ciphertext = blob[1 + NONCE_LENGTH :]
    try:
        return AESGCM(_aes_key(master_key)).decrypt(nonce, ciphertext, associated_data)
    except InvalidTag as exc:
        raise CryptoError("Blob cifrado inválido.") from exc


def _derive_legacy_key(master_key: bytes, label: bytes, nonce: bytes) -> bytes:
    return hmac.new(master_key, label + nonce, hashlib.sha256).digest()


def _legacy_keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    blocks = []
    counter = 0
    produced = 0
    while produced < length:
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        blocks.append(block)
        produced += _LEGACY_BLOCK_LENGTH
        counter += 1
    return b"".join(blocks)[:length]


def _decrypt_v1(master_key: bytes, blob: bytes, associated_data: bytes) -> bytes:
    """Descifrado del cifrado por flujo Encrypt-then-MAC original. El MAC se
    verifica ANTES de descifrar (`hmac.compare_digest`, tiempo constante): un
    blob alterado nunca llega a producir un XOR con el texto."""
    minimum_length = len(LEGACY_FORMAT_VERSION) + LEGACY_NONCE_LENGTH + LEGACY_MAC_LENGTH
    if len(blob) < minimum_length:
        raise CryptoError("Blob cifrado inválido.")

    nonce = blob[1 : 1 + LEGACY_NONCE_LENGTH]
    ciphertext = blob[1 + LEGACY_NONCE_LENGTH : -LEGACY_MAC_LENGTH]
    received_mac = blob[-LEGACY_MAC_LENGTH:]

    mac_key = _derive_legacy_key(master_key, _LEGACY_LABEL_AUTHENTICATION, nonce)
    expected_mac = hmac.new(mac_key, associated_data + nonce + ciphertext, hashlib.sha256).digest()

    if not hmac.compare_digest(received_mac, expected_mac):
        raise CryptoError("Blob cifrado inválido.")

    enc_key = _derive_legacy_key(master_key, _LEGACY_LABEL_ENCRYPTION, nonce)
    keystream = _legacy_keystream(enc_key, nonce, len(ciphertext))
    return bytes(a ^ b for a, b in zip(ciphertext, keystream, strict=True))
