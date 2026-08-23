"""Lector minimalista de capturas libpcap (.pcap/.cap) y pcapng (.pcapng).

Devuelve marcos de capa de enlace crudos junto al *linktype* de la captura, sin
dependencias externas. Soporta lo que producen airodump-ng / tcpdump / Wireshark
para tráfico WiFi:

  - libpcap clásico (magic a1b2c3d4 / d4c3b2a1, us y ns)
  - pcapng (bloques SHB / IDB / EPB / SPB)

Linktypes relevantes:
  105 = IEEE 802.11 (sin cabecera radiotap)
  127 = IEEE 802.11 + radiotap
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Iterator


LINKTYPE_IEEE802_11 = 105
LINKTYPE_IEEE802_11_RADIOTAP = 127


@dataclass(frozen=True)
class Frame:
    """Un marco de capa de enlace con su linktype."""

    linktype: int
    data: bytes


class PcapError(Exception):
    """Error al interpretar el fichero de captura."""


def iter_frames(path: str) -> Iterator[Frame]:
    """Itera los marcos de una captura, autodetectando el formato."""
    with open(path, "rb") as fh:
        magic = fh.read(4)
        fh.seek(0)
        raw = fh.read()

    if magic in (b"\xa1\xb2\xc3\xd4", b"\xd4\xc3\xb2\xa1",
                 b"\xa1\xb2\x3c\x4d", b"\x4d\x3c\xb2\xa1"):
        yield from _iter_libpcap(raw)
    elif magic == b"\x0a\x0d\x0d\x0a":
        yield from _iter_pcapng(raw)
    else:
        raise PcapError(
            f"Formato de captura no reconocido (magic {magic.hex()}). "
            "Se esperaba libpcap o pcapng."
        )


def _iter_libpcap(raw: bytes) -> Iterator[Frame]:
    magic = raw[:4]
    if magic in (b"\xa1\xb2\xc3\xd4", b"\xa1\xb2\x3c\x4d"):
        endian = ">"
    else:
        endian = "<"

    # Cabecera global: magic(4) ver_maj(2) ver_min(2) zone(4) sig(4) snap(4) net(4)
    if len(raw) < 24:
        raise PcapError("Cabecera libpcap incompleta.")
    linktype = struct.unpack(endian + "I", raw[20:24])[0]

    off = 24
    rec_hdr = struct.Struct(endian + "IIII")
    while off + 16 <= len(raw):
        _ts_sec, _ts_usec, incl_len, _orig_len = rec_hdr.unpack_from(raw, off)
        off += 16
        if off + incl_len > len(raw):
            break  # registro truncado al final
        yield Frame(linktype=linktype, data=raw[off : off + incl_len])
        off += incl_len


def _iter_pcapng(raw: bytes) -> Iterator[Frame]:
    # El orden de bytes se fija en el Section Header Block.
    endian = "<"
    off = 0
    # linktype por interface id (los EPB referencian una interface).
    interfaces: list[int] = []

    while off + 12 <= len(raw):
        # Cada bloque: type(4) total_len(4) ... total_len(4)
        block_type = struct.unpack_from(endian + "I", raw, off)[0]

        if block_type == 0x0A0D0D0A:  # Section Header Block
            bom = struct.unpack_from("<I", raw, off + 8)[0]
            endian = "<" if bom == 0x1A2B3C4D else ">"
            interfaces = []

        total_len = struct.unpack_from(endian + "I", raw, off + 4)[0]
        if total_len < 12 or off + total_len > len(raw):
            break

        if block_type == 0x00000001:  # Interface Description Block
            linktype = struct.unpack_from(endian + "H", raw, off + 8)[0]
            interfaces.append(linktype)

        elif block_type == 0x00000006:  # Enhanced Packet Block
            iface_id = struct.unpack_from(endian + "I", raw, off + 8)[0]
            cap_len = struct.unpack_from(endian + "I", raw, off + 20)[0]
            data = raw[off + 28 : off + 28 + cap_len]
            linktype = interfaces[iface_id] if iface_id < len(interfaces) else 0
            yield Frame(linktype=linktype, data=data)

        elif block_type == 0x00000003:  # Simple Packet Block
            cap_len = struct.unpack_from(endian + "I", raw, off + 8)[0]
            data = raw[off + 12 : off + 12 + cap_len]
            linktype = interfaces[0] if interfaces else 0
            yield Frame(linktype=linktype, data=data)

        off += total_len
