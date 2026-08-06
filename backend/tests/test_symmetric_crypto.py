"""El cifrado del cofre de credenciales cumple exactamente lo que promete.

Estos tests cubren las tres garantías del módulo `symmetric_crypto`:

1. Ida y vuelta: lo cifrado se descifra con la misma clave y los mismos
   `associated_data`, y con nada más.
2. Detección de manipulación: cualquier byte alterado, truncado o añadido
   produce `CryptoError`, sin distinguir el motivo (mensaje genérico).
3. Compatibilidad hacia atrás: los blobs del formato heredado (versión 1,
   el cifrado por flujo sobre HMAC-SHA256) siguen descifrándose, con las
   mismas garantías de manipulación. El vector heredado es ESTÁTICO —se
   generó con la implementación original antes de retirarla— para que la
   compatibilidad se compruebe contra el pasado real y no contra el propio
   código bajo test.
"""

from __future__ import annotations

import base64

import pytest
from pydantic import SecretStr

from app.infrastructure.security import symmetric_crypto
from app.infrastructure.security.master_key import decode_master_key
from app.infrastructure.security.symmetric_crypto import CryptoError, decrypt, encrypt

MASTER_KEY = bytes(range(32))
OTHER_KEY = bytes(range(1, 33))
PLAINTEXT = b"sk-una-credencial-de-prueba"
AAD = b"openai"

# Blob generado con la implementación v1 original (clave `MASTER_KEY`, nonce
# fijo, texto `sk-test-credencial-legacy`, associated_data `openai`).
LEGACY_BLOB = bytes.fromhex(
    "0100112233445566778899aabbccddeeff9b6b90aca9d754ab95f59d0d1732710c"
    "2e68265a95fc1ae23d30990200416c043c83c7ad8bed281c1b4a5deb4803bfa9f2"
    "7dee4bd244b54b60"
)
LEGACY_PLAINTEXT = b"sk-test-credencial-legacy"


class TestIdaYVuelta:
    def test_roundtrip_con_associated_data(self) -> None:
        blob = encrypt(MASTER_KEY, PLAINTEXT, associated_data=AAD)
        assert decrypt(MASTER_KEY, blob, associated_data=AAD) == PLAINTEXT

    def test_roundtrip_sin_associated_data(self) -> None:
        blob = encrypt(MASTER_KEY, PLAINTEXT)
        assert decrypt(MASTER_KEY, blob) == PLAINTEXT

    def test_texto_vacio(self) -> None:
        blob = encrypt(MASTER_KEY, b"", associated_data=AAD)
        assert decrypt(MASTER_KEY, blob, associated_data=AAD) == b""

    def test_cada_cifrado_produce_un_blob_distinto(self) -> None:
        """El nonce es aleatorio: cifrar dos veces lo mismo no repite blob
        (repetir nonce en GCM sería catastrófico)."""
        uno = encrypt(MASTER_KEY, PLAINTEXT, associated_data=AAD)
        otro = encrypt(MASTER_KEY, PLAINTEXT, associated_data=AAD)
        assert uno != otro

    def test_el_formato_producido_es_el_actual(self) -> None:
        blob = encrypt(MASTER_KEY, PLAINTEXT)
        assert blob[:1] == symmetric_crypto.FORMAT_VERSION


class TestDeteccionDeManipulacion:
    def test_cualquier_byte_alterado_falla(self) -> None:
        """Recorre TODAS las posiciones del blob: versión, nonce, texto
        cifrado y etiqueta. Ninguna alteración de un solo bit sobrevive."""
        blob = encrypt(MASTER_KEY, PLAINTEXT, associated_data=AAD)
        for indice in range(len(blob)):
            manipulado = bytearray(blob)
            manipulado[indice] ^= 0x01
            with pytest.raises(CryptoError):
                decrypt(MASTER_KEY, bytes(manipulado), associated_data=AAD)

    def test_blob_truncado_falla(self) -> None:
        blob = encrypt(MASTER_KEY, PLAINTEXT, associated_data=AAD)
        for longitud in range(len(blob)):
            with pytest.raises(CryptoError):
                decrypt(MASTER_KEY, blob[:longitud], associated_data=AAD)

    def test_byte_anadido_falla(self) -> None:
        blob = encrypt(MASTER_KEY, PLAINTEXT, associated_data=AAD)
        with pytest.raises(CryptoError):
            decrypt(MASTER_KEY, blob + b"\x00", associated_data=AAD)

    def test_version_desconocida_falla(self) -> None:
        blob = encrypt(MASTER_KEY, PLAINTEXT)
        with pytest.raises(CryptoError):
            decrypt(MASTER_KEY, b"\x7f" + blob[1:])

    def test_blob_vacio_falla(self) -> None:
        with pytest.raises(CryptoError):
            decrypt(MASTER_KEY, b"")

    def test_clave_equivocada_falla(self) -> None:
        blob = encrypt(MASTER_KEY, PLAINTEXT, associated_data=AAD)
        with pytest.raises(CryptoError):
            decrypt(OTHER_KEY, blob, associated_data=AAD)

    def test_associated_data_cruzada_falla(self) -> None:
        """Un blob cifrado para un proveedor no puede leerse como si fuera de
        otro: es la barrera que impide mezclar credenciales entre ficheros."""
        blob = encrypt(MASTER_KEY, PLAINTEXT, associated_data=b"openai")
        with pytest.raises(CryptoError):
            decrypt(MASTER_KEY, blob, associated_data=b"anthropic")

    def test_los_mensajes_de_error_no_distinguen_el_motivo(self) -> None:
        """Truncado, versión desconocida y MAC inválido producen el mismo
        mensaje genérico: no se dan pistas a quien manipule un blob."""
        blob = encrypt(MASTER_KEY, PLAINTEXT)
        mensajes = set()
        for roto in (b"", b"\x7f" + blob[1:], blob[:-1]):
            with pytest.raises(CryptoError) as excinfo:
                decrypt(MASTER_KEY, roto)
            mensajes.add(str(excinfo.value))
        assert len(mensajes) == 1


class TestFormatoHeredado:
    def test_el_blob_v1_se_descifra(self) -> None:
        resultado = decrypt(MASTER_KEY, LEGACY_BLOB, associated_data=AAD)
        assert resultado == LEGACY_PLAINTEXT

    def test_cualquier_byte_alterado_del_v1_falla(self) -> None:
        for indice in range(len(LEGACY_BLOB)):
            manipulado = bytearray(LEGACY_BLOB)
            manipulado[indice] ^= 0x01
            with pytest.raises(CryptoError):
                decrypt(MASTER_KEY, bytes(manipulado), associated_data=AAD)

    def test_v1_truncado_falla(self) -> None:
        for longitud in range(len(LEGACY_BLOB)):
            with pytest.raises(CryptoError):
                decrypt(MASTER_KEY, LEGACY_BLOB[:longitud], associated_data=AAD)

    def test_v1_con_associated_data_cruzada_falla(self) -> None:
        with pytest.raises(CryptoError):
            decrypt(MASTER_KEY, LEGACY_BLOB, associated_data=b"anthropic")

    def test_v1_con_clave_equivocada_falla(self) -> None:
        with pytest.raises(CryptoError):
            decrypt(OTHER_KEY, LEGACY_BLOB, associated_data=AAD)


class TestDecodeMasterKey:
    def test_decodifica_base64_urlsafe_sin_padding(self) -> None:
        """Las claves se generan como base64 urlsafe sin `=` de relleno; la
        decodificación debe reponer el padding que falte."""
        clave = bytes(range(32))
        codificada = base64.urlsafe_b64encode(clave).decode("ascii").rstrip("=")
        assert decode_master_key(SecretStr(codificada)) == clave

    def test_decodifica_base64_con_padding(self) -> None:
        clave = b"0123456789abcdef"
        codificada = base64.urlsafe_b64encode(clave).decode("ascii")
        assert decode_master_key(SecretStr(codificada)) == clave
