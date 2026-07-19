"""Salida segura de un comando: redacción y recorte (ADR 0009).

Función pura, así que aquí se puede ser exhaustivo sin lanzar un solo proceso.
Es el único camino por el que la salida de un comando llega a un registro o a
una respuesta HTTP, de modo que lo que se escape aquí, se escapa de la fábrica.
"""

from __future__ import annotations

import pytest

from app.domain.entities.command_run import (
    FORBIDDEN_PATH_PREFIXES,
    MAX_STREAM_BYTES,
    CommandOutput,
)
from app.domain.exceptions import DomainValidationError
from app.domain.services.output_safety import (
    redact,
    safe_output,
    truncate_head_and_tail,
)

RUTAS_CONOCIDAS = (
    ("/opt/cmg-ai-factory/workspaces/erp/erp--x--abc123", "<workspace>"),
    ("/opt/cmg-ai-factory/projects/erp", "<repo>"),
)


# --- Rutas ------------------------------------------------------------------


def test_sustituye_la_ruta_del_workspace_por_un_marcador() -> None:
    texto = "FAILED /opt/cmg-ai-factory/workspaces/erp/erp--x--abc123/tests/test_a.py::test_b"

    resultado = redact(texto, RUTAS_CONOCIDAS)

    assert resultado == "FAILED <workspace>/tests/test_a.py::test_b"


def test_la_ruta_mas_larga_gana() -> None:
    """Si se sustituyera la corta primero, la larga ya no existiría."""
    texto = "/opt/cmg-ai-factory/workspaces/erp/erp--x--abc123/app"
    conocidas = (("/opt/cmg-ai-factory", "<factory>"), *RUTAS_CONOCIDAS)

    assert redact(texto, conocidas) == "<workspace>/app"


def test_redacta_cualquier_ruta_absoluta_no_declarada() -> None:
    texto = "error en /home/aifactory/.ssh/id_ed25519 y en /etc/shadow"

    resultado = redact(texto)

    assert "/home/" not in resultado
    assert "/etc/" not in resultado
    assert resultado.count("<ruta>") == 2


def test_conserva_las_rutas_relativas() -> None:
    """Son justo la parte útil de un pytest o un ruff, y no revelan nada."""
    texto = "app/domain/entities/execution.py:42: error"

    assert redact(texto) == texto


@pytest.mark.parametrize("prefijo", FORBIDDEN_PATH_PREFIXES)
def test_ningun_prefijo_prohibido_sobrevive_a_la_redaccion(prefijo: str) -> None:
    """Redacción e invariante de CommandOutput comparten la lista de prefijos."""
    resultado = redact(f"algo pasa en {prefijo}algun/sitio/dentro")

    assert prefijo not in resultado


# --- Secretos ---------------------------------------------------------------


@pytest.mark.parametrize(
    "texto",
    [
        "API_KEY=abcdef0123456789abcdef",
        "api_key: abcdef0123456789abcdef",
        "AFA_API_KEYS=abcdef0123456789abcdef",
        "password = superclave123",
        "token: abcdef0123456789abcdef",
        "MI_SECRET_VALOR=abcdef0123456789",
        "Authorization: Bearer abcdef0123456789abcdef",
    ],
)
def test_redacta_valores_que_parecen_credenciales(texto: str) -> None:
    resultado = redact(texto)

    assert "<redactado>" in resultado
    assert "abcdef0123456789" not in resultado
    assert "superclave123" not in resultado


@pytest.mark.parametrize(
    "token",
    [
        "ghp_0123456789abcdefghijklmnop",
        "sk-0123456789abcdefghijklmnop",
        "AKIA0123456789ABCDEF",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NSJ9.abcdefghij",
    ],
)
def test_redacta_credenciales_reconocibles_sin_etiqueta(token: str) -> None:
    """No hace falta que alguien las presente: la forma ya las delata."""
    resultado = redact(f"se ha usado {token} al conectar")

    assert token not in resultado
    assert "<redactado>" in resultado


def test_redacta_un_bloque_de_clave_privada_entero() -> None:
    texto = "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\ndef\n-----END OPENSSH PRIVATE KEY-----"

    resultado = redact(texto)

    assert "PRIVATE KEY" not in resultado
    assert resultado == "<redactado>"


def test_el_nombre_de_la_variable_se_conserva() -> None:
    """Saber que había un token es útil; su contenido no."""
    resultado = redact("API_KEY=abcdef0123456789")

    assert resultado.startswith("API_KEY=")


# --- Recorte ----------------------------------------------------------------


def test_no_recorta_lo_que_cabe() -> None:
    texto, recortado = truncate_head_and_tail("corto", limit_bytes=100)

    assert texto == "corto"
    assert recortado is False


def test_conserva_cabeza_y_cola() -> None:
    """El error suele estar al final: quedarse solo con el principio no vale."""
    texto = "INICIO" + ("x" * 5000) + "FINAL"

    resultado, recortado = truncate_head_and_tail(texto, limit_bytes=512)

    assert recortado is True
    assert resultado.startswith("INICIO")
    assert resultado.endswith("FINAL")
    assert "bytes omitidos" in resultado


def test_el_recorte_respeta_el_limite() -> None:
    resultado, _ = truncate_head_and_tail("y" * 100_000, limit_bytes=1024)

    assert len(resultado.encode("utf-8")) <= 1024


def test_el_recorte_no_parte_caracteres_multibyte() -> None:
    resultado, _ = truncate_head_and_tail("ñ" * 10_000, limit_bytes=512)

    # Si partiera un carácter en dos, esto lanzaría al codificar de vuelta.
    resultado.encode("utf-8")


# --- Composición ------------------------------------------------------------


def test_se_redacta_antes_de_recortar() -> None:
    """Recortar primero podría partir un secreto y dejar visible la mitad."""
    relleno = "z" * (MAX_STREAM_BYTES * 2)
    texto = f"API_KEY=abcdef0123456789abcdef\n{relleno}\nfinal"

    salida = safe_output(texto, "")

    assert "abcdef0123456789" not in salida.stdout
    assert salida.stdout_truncated is True


def test_la_salida_segura_cabe_en_el_limite() -> None:
    salida = safe_output("a" * 100_000, "b" * 100_000)

    assert len(salida.stdout.encode("utf-8")) <= MAX_STREAM_BYTES
    assert len(salida.stderr.encode("utf-8")) <= MAX_STREAM_BYTES
    assert salida.stdout_truncated and salida.stderr_truncated


def test_la_salida_segura_no_lleva_rutas() -> None:
    salida = safe_output(
        "corriendo en /opt/cmg-ai-factory/workspaces/erp/erp--x--abc123",
        "fallo en /home/aifactory/.config/algo",
        known_paths=RUTAS_CONOCIDAS,
    )

    assert "<workspace>" in salida.stdout
    assert "/opt/" not in salida.stdout
    assert "/home/" not in salida.stderr


def test_marca_solo_el_flujo_recortado() -> None:
    salida = safe_output("a" * 100_000, "corto")

    assert salida.stdout_truncated is True
    assert salida.stderr_truncated is False


# --- La invariante de la entidad -------------------------------------------


def test_no_se_puede_construir_una_salida_demasiado_grande() -> None:
    """El límite es una invariante, no una comprobación que se pueda saltar."""
    with pytest.raises(DomainValidationError, match="límite"):
        CommandOutput(stdout="x" * (MAX_STREAM_BYTES + 1))


def test_no_se_puede_construir_una_salida_con_rutas_absolutas() -> None:
    with pytest.raises(DomainValidationError, match="rutas absolutas"):
        CommandOutput(stderr="fallo en /opt/cmg-ai-factory/projects/erp")


def test_el_mensaje_de_error_no_repite_la_ruta() -> None:
    """Un mensaje que incluyera el fragmento filtraría justo lo que rechaza."""
    with pytest.raises(DomainValidationError) as error:
        CommandOutput(stdout="/home/aifactory/.ssh/id_rsa")

    assert "/home/" not in str(error.value)
