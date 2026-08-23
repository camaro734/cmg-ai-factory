"""Interfaz de línea de comandos del motor de referencia.

Subcomandos:
  estimate  Estima el tiempo de descifrado según longitud/alfabeto y hardware.
  info      Lista los handshakes encontrados en una captura.
  crack     Ataque de diccionario offline contra un handshake propio.

Ejemplos:
  python -m wifi_auditor estimate --length 8 --charset alnum --rig gpu-high
  python -m wifi_auditor estimate --password "MiClave2024!" --rig gpu-farm
  python -m wifi_auditor info --capture captura.cap
  python -m wifi_auditor crack --capture captura.cap --wordlist rockyou.txt \\
      --ssid MiRedWiFi --i-own-this-network
"""

from __future__ import annotations

import argparse
import sys
import time

from .estimate import (
    CHARSETS,
    RIGS,
    estimate_bruteforce,
    humanize_seconds,
)

LEGAL = (
    "AVISO LEGAL: usa esta herramienta SOLO en redes de tu propiedad o con\n"
    "autorización explícita por escrito. Acceder a redes ajenas es ilegal."
)


def _password_charset_size(password: str) -> int:
    import string

    size = 0
    if any(c in string.ascii_lowercase for c in password):
        size += 26
    if any(c in string.ascii_uppercase for c in password):
        size += 26
    if any(c in string.digits for c in password):
        size += 10
    if any(c in string.punctuation for c in password):
        size += len(string.punctuation)
    return size or 1


def cmd_estimate(args: argparse.Namespace) -> int:
    rig_rate = RIGS.get(args.rig, RIGS["gpu-high"])
    if args.password:
        charset_size = _password_charset_size(args.password)
        length = len(args.password)
        print(f"Contraseña de ejemplo: {len(args.password)} caracteres")
    else:
        charset_size = CHARSETS[args.charset]
        length = args.length
        print(f"Alfabeto: {args.charset} ({charset_size} símbolos), longitud {length}")

    est = estimate_bruteforce(charset_size, length, rig_rate)
    print(f"Hardware: {args.rig} (~{rig_rate:,.0f} intentos/s)")
    print(f"Combinaciones posibles: {est.keyspace:,}")
    print(f"Entropía: {est.entropy_bits:.1f} bits")
    print(f"Tiempo medio esperado: {humanize_seconds(est.average_seconds)}")
    print(f"Peor caso (exhaustivo): {humanize_seconds(est.worst_case_seconds)}")
    return 0


def _load_capture(path: str, ssid: str | None):
    from .dot11 import extract_handshakes
    from .pcap import iter_frames

    frames = list(iter_frames(path))
    return extract_handshakes(frames, ssid_override=ssid)


def cmd_info(args: argparse.Namespace) -> int:
    handshakes = _load_capture(args.capture, args.ssid)
    if not handshakes:
        print("No se encontraron handshakes completos en la captura.")
        print("Sugerencia: pasa --ssid si el beacon no está en la captura.")
        return 1
    for i, hs in enumerate(handshakes, 1):
        ap = hs.ap_mac.hex(":")
        client = hs.client_mac.hex(":")
        ver = {1: "WPA/TKIP", 2: "WPA2/CCMP"}.get(hs.key_version, str(hs.key_version))
        print(f"[{i}] SSID={hs.ssid!r}  AP={ap}  cliente={client}  {ver}")
    return 0


def cmd_crack(args: argparse.Namespace) -> int:
    if not args.i_own_this_network:
        print(LEGAL, file=sys.stderr)
        print(
            "\nRepite el comando con --i-own-this-network para confirmar que la\n"
            "red es tuya o tienes autorización.",
            file=sys.stderr,
        )
        return 2

    handshakes = _load_capture(args.capture, args.ssid)
    if not handshakes:
        print("No se encontraron handshakes completos en la captura.", file=sys.stderr)
        return 1
    hs = handshakes[0]
    print(f"Auditando SSID={hs.ssid!r} (AP {hs.ap_mac.hex(':')})")

    start = time.time()
    tried = 0
    with open(args.wordlist, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            passphrase = line.rstrip("\r\n")
            if len(passphrase) < 8 or len(passphrase) > 63:
                continue  # WPA2 exige entre 8 y 63 caracteres
            tried += 1
            if hs.matches(passphrase):
                elapsed = time.time() - start
                print(f"\n[+] CONTRASEÑA ENCONTRADA: {passphrase!r}")
                print(f"    {tried:,} candidatas probadas en {elapsed:.1f} s")
                return 0
            if tried % 500 == 0:
                rate = tried / max(time.time() - start, 1e-9)
                print(f"  {tried:,} probadas... ({rate:,.0f}/s)", end="\r", flush=True)

    print(f"\n[-] Contraseña no encontrada tras {tried:,} candidatas.")
    return 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wifi_auditor",
        description="Auditor educativo de WPA/WPA2-PSK (solo redes propias).",
    )
    sub = p.add_subparsers(dest="command", required=True)

    pe = sub.add_parser("estimate", help="Estimar tiempo de descifrado.")
    pe.add_argument("--password", help="Contraseña concreta a evaluar.")
    pe.add_argument(
        "--charset", choices=list(CHARSETS), default="alnum",
        help="Alfabeto asumido (por defecto alnum).",
    )
    pe.add_argument("--length", type=int, default=8, help="Longitud (por defecto 8).")
    pe.add_argument(
        "--rig", choices=list(RIGS), default="gpu-high",
        help="Hardware asumido del atacante.",
    )
    pe.set_defaults(func=cmd_estimate)

    pi = sub.add_parser("info", help="Listar handshakes de una captura.")
    pi.add_argument("--capture", required=True, help="Fichero .cap/.pcap/.pcapng.")
    pi.add_argument("--ssid", help="SSID si no hay beacon en la captura.")
    pi.set_defaults(func=cmd_info)

    pc = sub.add_parser("crack", help="Ataque de diccionario offline (red propia).")
    pc.add_argument("--capture", required=True, help="Fichero .cap/.pcap/.pcapng.")
    pc.add_argument("--wordlist", required=True, help="Lista de contraseñas.")
    pc.add_argument("--ssid", help="SSID si no hay beacon en la captura.")
    pc.add_argument(
        "--i-own-this-network", action="store_true", dest="i_own_this_network",
        help="Confirma que la red es tuya o tienes autorización.",
    )
    pc.set_defaults(func=cmd_crack)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
