"""Estimación del tiempo de descifrado de una contraseña WPA/WPA2.

La pregunta "¿en cuánto tiempo se descifra mi WiFi?" no tiene una respuesta
única: depende por completo de la contraseña y del hardware del atacante. Este
módulo hace la cuenta explícita.

Idea clave: contra WPA2-PSK no existe atajo matemático. Capturado el handshake,
el atacante solo puede *adivinar* contraseñas y comprobarlas una a una. El coste
de cada intento está dominado por PBKDF2 (4096 iteraciones), así que el ritmo se
mide en "intentos por segundo" y depende del hardware:

  - CPU portátil ................ ~1e3 - 1e4  intentos/s
  - GPU de gama media (hashcat) . ~1e5 - 5e5  intentos/s
  - GPU de gama alta ............ ~1e6 - 2e6  intentos/s
  - Granja/cluster de GPUs ...... ~1e7 - 1e9  intentos/s

Las cifras son órdenes de magnitud; sirven para razonar, no como benchmark.
"""

from __future__ import annotations

import math
import string
from dataclasses import dataclass


# Ritmos de referencia (intentos/segundo) para WPA2 (PBKDF2-SHA1, 4096 iter).
RIGS: dict[str, float] = {
    "cpu-laptop": 5e3,
    "gpu-mid": 3e5,
    "gpu-high": 1.5e6,
    "gpu-farm": 5e8,
}

# Conjuntos de caracteres habituales y su tamaño.
CHARSETS: dict[str, int] = {
    "digits": len(string.digits),  # 10
    "lower": len(string.ascii_lowercase),  # 26
    "lower+digits": len(string.ascii_lowercase + string.digits),  # 36
    "alpha": len(string.ascii_letters),  # 52
    "alnum": len(string.ascii_letters + string.digits),  # 62
    "alnum+symbols": len(string.ascii_letters + string.digits + string.punctuation),  # 94
}


@dataclass(frozen=True)
class Estimate:
    """Resultado de una estimación de fuerza bruta."""

    keyspace: int  # número total de combinaciones posibles
    guesses_per_second: float
    entropy_bits: float
    # Tiempo medio esperado (la mitad del espacio) y peor caso (todo el espacio).
    average_seconds: float
    worst_case_seconds: float


def keyspace_size(charset_size: int, length: int) -> int:
    """Combinaciones de una contraseña de longitud fija sobre un alfabeto."""
    if charset_size <= 0 or length <= 0:
        return 0
    return charset_size**length


def estimate_bruteforce(
    charset_size: int, length: int, guesses_per_second: float
) -> Estimate:
    """Estima el tiempo de fuerza bruta exhaustiva para una long./alfabeto dados."""
    if guesses_per_second <= 0:
        raise ValueError("guesses_per_second debe ser > 0")
    space = keyspace_size(charset_size, length)
    entropy = math.log2(space) if space > 0 else 0.0
    worst = space / guesses_per_second
    return Estimate(
        keyspace=space,
        guesses_per_second=guesses_per_second,
        entropy_bits=entropy,
        average_seconds=worst / 2,
        worst_case_seconds=worst,
    )


def estimate_dictionary(
    wordlist_size: int, guesses_per_second: float
) -> Estimate:
    """Estima el tiempo de un ataque de diccionario de tamaño conocido."""
    if guesses_per_second <= 0:
        raise ValueError("guesses_per_second debe ser > 0")
    entropy = math.log2(wordlist_size) if wordlist_size > 0 else 0.0
    worst = wordlist_size / guesses_per_second
    return Estimate(
        keyspace=wordlist_size,
        guesses_per_second=guesses_per_second,
        entropy_bits=entropy,
        average_seconds=worst / 2,
        worst_case_seconds=worst,
    )


def humanize_seconds(seconds: float) -> str:
    """Convierte una duración en segundos a una cadena legible."""
    if seconds == float("inf"):
        return "prácticamente infinito"
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    units = [
        ("año", 365.25 * 24 * 3600),
        ("día", 24 * 3600),
        ("hora", 3600),
        ("minuto", 60),
        ("segundo", 1),
    ]
    # Para escalas enormes, expresar directamente en años.
    years = seconds / (365.25 * 24 * 3600)
    if years >= 1000:
        if years >= 1e12:
            return f"{years:.1e} años"
        return f"{years:,.0f} años"

    parts: list[str] = []
    remaining = seconds
    for name, size in units:
        if remaining >= size:
            value = int(remaining // size)
            remaining -= value * size
            plural = "s" if value != 1 and name != "mes" else ""
            parts.append(f"{value} {name}{plural}")
        if len(parts) == 2:  # basta con las dos unidades más significativas
            break
    return " ".join(parts) if parts else "menos de 1 segundo"
