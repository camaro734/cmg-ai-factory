"""Test de extremo a extremo: construir una captura pcap sintética con un
handshake real y comprobar que el parser + el ataque de diccionario recuperan
la contraseña. Valida el parser 802.11/EAPOL y el motor criptográfico juntos.
"""

import struct

from wifi_auditor.dot11 import extract_handshakes
from wifi_auditor.pcap import LINKTYPE_IEEE802_11, iter_frames
from wifi_auditor.wpa_crypto import compute_mic, derive_pmk, derive_ptk

AP = bytes.fromhex("aabbccddeeff")
CLIENT = bytes.fromhex("112233445566")
ANONCE = bytes(range(1, 33))
SNONCE = bytes(range(33, 65))
SSID = "RedDePrueba"
PASSPHRASE = "clave-secreta-123"


def _build_eapol(key_info: int, nonce: bytes, mic: bytes = b"\x00" * 16) -> bytes:
    body = bytearray(95)
    body[0] = 2  # descriptor RSN
    struct.pack_into(">H", body, 1, key_info)
    struct.pack_into(">H", body, 3, 16)  # key length
    body[13:45] = nonce  # nonce (eapol offset 17)
    body[77:93] = mic  # mic (eapol offset 81)
    return bytes([2, 3]) + struct.pack(">H", len(body)) + bytes(body)


def _data_frame(from_ds: bool, addr1: bytes, addr2: bytes, addr3: bytes,
                eapol: bytes) -> bytes:
    fc0 = 0x08  # data, subtype 0
    fc1 = 0x02 if from_ds else 0x01
    hdr = bytes([fc0, fc1, 0, 0]) + addr1 + addr2 + addr3 + bytes([0, 0])
    llc_snap = bytes([0xAA, 0xAA, 0x03, 0x00, 0x00, 0x00, 0x88, 0x8E])
    return hdr + llc_snap + eapol


def _beacon(ssid: str) -> bytes:
    fc = bytes([0x80, 0x00, 0, 0])
    hdr = fc + b"\xff" * 6 + AP + AP + bytes([0, 0])
    fixed = b"\x00" * 8 + b"\x64\x00" + b"\x01\x04"  # timestamp, interval, caps
    ssid_tag = bytes([0, len(ssid)]) + ssid.encode()
    return hdr + fixed + ssid_tag


def _write_pcap(path: str, frames: list[bytes]) -> None:
    with open(path, "wb") as fh:
        fh.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535,
                             LINKTYPE_IEEE802_11))
        for i, data in enumerate(frames):
            fh.write(struct.pack("<IIII", i, 0, len(data), len(data)))
            fh.write(data)


def _make_capture(path: str) -> None:
    pmk = derive_pmk(PASSPHRASE, SSID)
    kck = derive_ptk(pmk, AP, CLIENT, ANONCE, SNONCE)[:16]

    msg1 = _data_frame(True, CLIENT, AP, AP, _build_eapol(0x008A, ANONCE))
    eapol_zero = _build_eapol(0x010A, SNONCE)
    mic = compute_mic(kck, eapol_zero, 2)
    msg2 = _data_frame(False, AP, CLIENT, AP, _build_eapol(0x010A, SNONCE, mic))

    _write_pcap(path, [_beacon(SSID), msg1, msg2])


def test_extract_and_crack(tmp_path):
    cap = tmp_path / "handshake.cap"
    _make_capture(str(cap))

    handshakes = extract_handshakes(list(iter_frames(str(cap))))
    assert len(handshakes) == 1
    hs = handshakes[0]
    assert hs.ssid == SSID
    assert hs.ap_mac == AP
    assert hs.client_mac == CLIENT
    assert hs.key_version == 2

    # El ataque de diccionario encuentra la clave correcta y descarta las malas.
    assert hs.matches(PASSPHRASE) is True
    assert hs.matches("password") is False


def test_ssid_override_without_beacon(tmp_path):
    """Sin beacon en la captura, el SSID debe poder pasarse a mano."""
    pmk = derive_pmk(PASSPHRASE, SSID)
    kck = derive_ptk(pmk, AP, CLIENT, ANONCE, SNONCE)[:16]
    msg1 = _data_frame(True, CLIENT, AP, AP, _build_eapol(0x008A, ANONCE))
    mic = compute_mic(kck, _build_eapol(0x010A, SNONCE), 2)
    msg2 = _data_frame(False, AP, CLIENT, AP, _build_eapol(0x010A, SNONCE, mic))

    cap = tmp_path / "no_beacon.cap"
    _write_pcap(str(cap), [msg1, msg2])

    assert extract_handshakes(list(iter_frames(str(cap)))) == []
    override = extract_handshakes(list(iter_frames(str(cap))), ssid_override=SSID)
    assert len(override) == 1
    assert override[0].matches(PASSPHRASE)
