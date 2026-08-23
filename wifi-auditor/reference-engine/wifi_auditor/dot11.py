"""Extracción del 4-way handshake WPA/WPA2 desde marcos 802.11.

Interpreta cabeceras radiotap + 802.11 + LLC/SNAP + EAPOL-Key para localizar los
mensajes 1 y 2 del handshake y construir objetos Handshake listos para auditar.

Solo lee; nunca inyecta ni transmite nada.
"""

from __future__ import annotations

import struct
from typing import Iterable

from .pcap import Frame, LINKTYPE_IEEE802_11_RADIOTAP
from .wpa_crypto import Handshake

EAPOL_ETHERTYPE = 0x888E
EAPOL_TYPE_KEY = 3

# Bits de Key Information (EAPOL-Key).
KI_PAIRWISE = 0x0008
KI_INSTALL = 0x0040
KI_ACK = 0x0080
KI_MIC = 0x0100
KI_SECURE = 0x0200

# Offsets dentro del marco EAPOL-Key completo (incluyendo la cabecera EAPOL de
# 4 bytes: version, type, length). Layout del descriptor de clave IEEE 802.11i:
#   [0]version [1]type [2:4]length [4]desc_type [5:7]key_info [7:9]key_len
#   [9:17]replay [17:49]nonce [49:65]iv [65:73]rsc [73:81]id [81:97]mic ...
KEYINFO_OFFSET = 5
NONCE_OFFSET = 17
NONCE_LEN = 32
MIC_OFFSET = 81
MIC_LEN = 16


def _strip_radiotap(data: bytes) -> bytes:
    """Quita la cabecera radiotap; su longitud está en los bytes 2-3 (LE)."""
    if len(data) < 4:
        return b""
    rt_len = struct.unpack_from("<H", data, 2)[0]
    return data[rt_len:]


def _parse_dot11(data: bytes):
    """Devuelve (type, subtype, to_ds, from_ds, protected, addr1, addr2, addr3, body)."""
    if len(data) < 24:
        return None
    fc = data[0]
    flags = data[1]
    version = fc & 0x03
    if version != 0:
        return None
    ftype = (fc >> 2) & 0x03
    subtype = (fc >> 4) & 0x0F
    to_ds = bool(flags & 0x01)
    from_ds = bool(flags & 0x02)
    protected = bool(flags & 0x40)

    addr1 = data[4:10]
    addr2 = data[10:16]
    addr3 = data[16:22]

    hdr_len = 24
    if to_ds and from_ds:  # addr4 presente
        hdr_len += 6
    if ftype == 2 and (subtype & 0x08):  # QoS data => 2 bytes de QoS control
        hdr_len += 2

    body = data[hdr_len:]
    return (ftype, subtype, to_ds, from_ds, protected, addr1, addr2, addr3, body)


def _eapol_from_data(parsed) -> bytes | None:
    """Extrae el marco EAPOL de un cuerpo de datos con LLC/SNAP."""
    (ftype, subtype, to_ds, from_ds, protected, a1, a2, a3, body) = parsed
    if ftype != 2 or protected:
        return None
    # LLC/SNAP: AA AA 03 00 00 00 <ethertype>
    if len(body) < 8 or body[0] != 0xAA or body[1] != 0xAA or body[2] != 0x03:
        return None
    ethertype = struct.unpack_from(">H", body, 6)[0]
    if ethertype != EAPOL_ETHERTYPE:
        return None
    return body[8:]


def _ssid_from_beacon(parsed) -> tuple[bytes, str] | None:
    """Devuelve (bssid, ssid) si el marco es un beacon/probe response."""
    (ftype, subtype, to_ds, from_ds, protected, a1, a2, a3, body) = parsed
    if ftype != 0 or subtype not in (8, 5):  # beacon(8) / probe response(5)
        return None
    bssid = a3
    tagged = body[12:]  # tras timestamp(8)+interval(2)+caps(2)
    i = 0
    while i + 2 <= len(tagged):
        tag_id = tagged[i]
        tag_len = tagged[i + 1]
        val = tagged[i + 2 : i + 2 + tag_len]
        if tag_id == 0:  # SSID
            try:
                return bssid, val.decode("utf-8")
            except UnicodeDecodeError:
                return bssid, val.decode("latin-1")
        i += 2 + tag_len
    return None


def extract_handshakes(
    frames: Iterable[Frame], ssid_override: str | None = None
) -> list[Handshake]:
    """Recorre los marcos y reconstruye los handshakes completos que encuentre."""
    # anonce por (ap, client); datos de msg2 por (ap, client).
    m1: dict[tuple[bytes, bytes], bytes] = {}
    m2: dict[tuple[bytes, bytes], tuple[bytes, bytes, bytes, int]] = {}
    ssids: dict[bytes, str] = {}

    for frame in frames:
        data = frame.data
        if frame.linktype == LINKTYPE_IEEE802_11_RADIOTAP:
            data = _strip_radiotap(data)
        parsed = _parse_dot11(data)
        if parsed is None:
            continue

        beacon = _ssid_from_beacon(parsed)
        if beacon is not None:
            ssids.setdefault(beacon[0], beacon[1])
            continue

        eapol = _eapol_from_data(parsed)
        if eapol is None or len(eapol) < MIC_OFFSET + MIC_LEN:
            continue
        if eapol[1] != EAPOL_TYPE_KEY:
            continue

        key_info = struct.unpack_from(">H", eapol, KEYINFO_OFFSET)[0]
        key_version = key_info & 0x0007
        nonce = eapol[NONCE_OFFSET : NONCE_OFFSET + NONCE_LEN]

        (_ft, _st, to_ds, from_ds, _prot, a1, a2, a3, _b) = parsed
        if from_ds and not to_ds:  # AP -> cliente
            ap, client = a2, a1
        elif to_ds and not from_ds:  # cliente -> AP
            ap, client = a1, a2
        else:
            ap, client = a3, a2

        key = (ap, client)
        is_ack = bool(key_info & KI_ACK)
        is_mic = bool(key_info & KI_MIC)
        is_secure = bool(key_info & KI_SECURE)

        if is_ack and not is_mic:
            # Mensaje 1: el AP envía el ANonce.
            m1[key] = nonce
        elif is_mic and not is_ack and not is_secure:
            # Mensaje 2: el cliente envía SNonce + MIC.
            mic = eapol[MIC_OFFSET : MIC_OFFSET + MIC_LEN]
            zeroed = bytearray(eapol)
            for j in range(MIC_OFFSET, MIC_OFFSET + MIC_LEN):
                zeroed[j] = 0
            m2[key] = (nonce, mic, bytes(zeroed), key_version)

    handshakes: list[Handshake] = []
    for key, (snonce, mic, frame_bytes, key_version) in m2.items():
        anonce = m1.get(key)
        if anonce is None:
            continue
        ap, client = key
        ssid = ssid_override or ssids.get(ap)
        if ssid is None:
            continue  # sin SSID no se puede derivar la PMK
        handshakes.append(
            Handshake(
                ssid=ssid,
                ap_mac=ap,
                client_mac=client,
                anonce=anonce,
                snonce=snonce,
                key_version=key_version,
                eapol_frame=frame_bytes,
                mic=mic,
            )
        )
    return handshakes
