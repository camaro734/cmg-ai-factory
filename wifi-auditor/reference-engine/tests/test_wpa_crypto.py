"""Tests de la criptografía WPA/WPA2 contra vectores conocidos."""

from wifi_auditor.wpa_crypto import (
    Handshake,
    compute_mic,
    derive_pmk,
    derive_ptk,
)


def test_pmk_known_vectors():
    # Vectores PBKDF2-HMAC-SHA1 publicados en IEEE 802.11i.
    assert (
        derive_pmk("password", "IEEE").hex()
        == "f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e"
    )
    assert (
        derive_pmk("ThisIsAPassword", "ThisIsASSID").hex()
        == "0dc0d6eb90555ed6419756b9a15ec3e3209b63df707dd508d14581f8982721af"
    )


def test_ptk_length_and_determinism():
    pmk = derive_pmk("clave-de-prueba", "MiRed")
    ap = bytes.fromhex("aabbccddeeff")
    cl = bytes.fromhex("112233445566")
    an = bytes(range(32))
    sn = bytes(range(32, 64))
    ptk1 = derive_ptk(pmk, ap, cl, an, sn)
    ptk2 = derive_ptk(pmk, cl, ap, sn, an)  # orden inverso -> mismo resultado
    assert len(ptk1) == 48
    assert ptk1 == ptk2  # min/max hace la derivación simétrica


def _synthetic_handshake(passphrase: str, ssid: str) -> Handshake:
    """Construye un handshake válido cerrado sobre sí mismo para una contraseña."""
    ap = bytes.fromhex("aabbccddeeff")
    cl = bytes.fromhex("112233445566")
    an = bytes(range(1, 33))
    sn = bytes(range(33, 65))
    pmk = derive_pmk(passphrase, ssid)
    ptk = derive_ptk(pmk, ap, cl, an, sn)
    kck = ptk[:16]
    # Marco EAPOL de 8 bytes de ejemplo (el contenido exacto es indiferente
    # mientras el MIC se calcule sobre el mismo marco con el MIC a cero).
    frame = bytes([2, 3, 0, 4]) + b"\x00" * 12
    mic = compute_mic(kck, frame, 2)
    return Handshake(
        ssid=ssid, ap_mac=ap, client_mac=cl, anonce=an, snonce=sn,
        key_version=2, eapol_frame=frame, mic=mic,
    )


def test_matches_correct_and_incorrect():
    hs = _synthetic_handshake("SuperClave2024", "LaboratorioWiFi")
    assert hs.matches("SuperClave2024") is True
    assert hs.matches("otra-clave") is False


def test_matches_pmk_equivalent():
    hs = _synthetic_handshake("clave-correcta", "RedTest")
    good = derive_pmk("clave-correcta", "RedTest")
    bad = derive_pmk("clave-mala", "RedTest")
    assert hs.matches_pmk(good) is True
    assert hs.matches_pmk(bad) is False
