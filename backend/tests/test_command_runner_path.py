"""El PATH del Command Runner: validación, aislamiento y fallo seguro (ADR 0009).

El PATH es la lista de sitios donde el sistema busca el binario de un comando.
Si se hereda del servidor, un comando del catálogo alcanza cualquier herramienta
que el usuario tenga instalada; si admite rutas relativas, se resuelve contra el
directorio de trabajo —un workspace donde un agente puede escribir— y cualquier
fichero ejecutable de ahí se convierte en un binario candidato.

De ahí que se declare, se valide **al arrancar** y no se herede nunca.

## Dos responsabilidades, deliberadamente separadas

**A. Validación estructural** del PATH configurado: absoluto, no vacío, sin
duplicados, sin comodines, sin directorios donde escriben los agentes. Es
aritmética sobre cadenas: no toca el disco y da igual en qué máquina corra.

**B. Localización real** de herramientas: se crean ejecutables ficticios en un
directorio temporal y se comprueba que se encuentran con un PATH construido con
ese directorio. **No depende de que existan `uv`, `node` o `npm` en la máquina**,
ni de `/home/aifactory`, ni de una versión concreta de Node.

Una versión anterior de este fichero comprobaba B contra el PATH real del VPS
leído de `infra/.env.example`. Pasaba en el VPS y fallaba en CI, que es el
comportamiento exactamente equivocado: un test que solo pasa en una máquina no
comprueba el código, comprueba la máquina.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.domain.ports.command_executor import CommandInvocation
from app.infrastructure.process.sandboxed_command_executor import (
    START_FAILURE_MESSAGE,
    SandboxedCommandExecutor,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_EXAMPLE = REPO_ROOT / "infra" / ".env.example"

#: Herramientas que el Command Runner debe poder localizar por PATH.
#:
#: `pytest`, `ruff` y `mypy` NO están, y no es un olvido: viven en el entorno
#: virtual del proyecto y se invocan como `uv run pytest`, que los resuelve
#: desde ahí. Meter `backend/.venv/bin` en el PATH sería añadir un directorio
#: que está DENTRO del workspace a la lista de sitios donde se buscan binarios.
HERRAMIENTAS_NECESARIAS = ("uv", "python3", "node", "npm", "npx")


def _settings(**overrides: object) -> Settings:
    """Ajustes válidos salvo por lo que el test quiera romper."""
    return Settings(
        api_keys=[{"principal_id": "test", "role": "admin", "key": "k" * 40}],  # type: ignore[arg-type]
        **overrides,  # type: ignore[arg-type]
    )


def _crear_ejecutable(ruta: Path) -> None:
    """Ejecutable ficticio que sale con 0. Sin shell por parte del test.

    El shebang lleva la ruta absoluta del intérprete a propósito: con
    `/usr/bin/env python3` dependería del PATH del proceso hijo, que es
    justamente lo que estos tests manipulan.
    """
    ruta.write_text(f"#!{sys.executable}\nraise SystemExit(0)\n", encoding="utf-8")
    ruta.chmod(ruta.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def caja_de_herramientas(tmp_path: Path) -> Path:
    """Directorio con un ejecutable ficticio por cada herramienta necesaria.

    Aquí está la independencia de máquina: no se busca `uv` en el sistema, se
    fabrica uno. Lo que se comprueba es el mecanismo de localización, no qué hay
    instalado en el runner de turno.
    """
    directorio = tmp_path / "herramientas"
    directorio.mkdir()
    for herramienta in HERRAMIENTAS_NECESARIAS:
        _crear_ejecutable(directorio / herramienta)
    return directorio


# ===========================================================================
# A. Validación estructural del PATH configurado
#
# Sin disco y sin máquina: solo cadenas.
# ===========================================================================


def test_un_path_valido_se_acepta_tal_cual() -> None:
    ajustes = _settings(command_runner_path="/usr/local/bin:/usr/bin:/bin")

    assert ajustes.command_runner_path == "/usr/local/bin:/usr/bin:/bin"


def test_el_path_se_valida_al_construir_los_ajustes() -> None:
    """No al usarse: un PATH inválido debe impedir que el proceso levante.

    `create_app()` construye los ajustes antes de montar nada, así que un fallo
    aquí es un proceso que no llega a servir ni una petición.
    """
    with pytest.raises(ValidationError):
        _settings(command_runner_path="relativo")


def test_un_path_vacio_se_rechaza() -> None:
    with pytest.raises(ValidationError, match="no puede estar vacío"):
        _settings(command_runner_path="")


def test_un_path_de_solo_separadores_se_rechaza() -> None:
    """'::' son entradas vacías, que POSIX interpreta como el directorio actual."""
    with pytest.raises(ValidationError, match="no puede estar vacío"):
        _settings(command_runner_path="::")


@pytest.mark.parametrize(
    "valor",
    [
        "bin",
        "../bin",
        "./herramientas",
        "/usr/bin:relativo",
        "~/.local/bin",
    ],
)
def test_una_ruta_relativa_se_rechaza(valor: str) -> None:
    """Se resolvería contra el workspace, donde un agente puede escribir."""
    with pytest.raises(ValidationError, match="absolutos"):
        _settings(command_runner_path=valor)


def test_el_directorio_actual_se_rechaza_con_su_propio_mensaje() -> None:
    """También es relativo, pero es el caso peligroso por excelencia."""
    with pytest.raises(ValidationError, match="directorio actual"):
        _settings(command_runner_path="/usr/bin:.")


def test_las_entradas_vacias_intermedias_se_descartan() -> None:
    """'/usr/bin::/bin' lleva un directorio actual implícito en medio."""
    ajustes = _settings(command_runner_path="/usr/bin::/bin:")

    assert ajustes.command_runner_path == "/usr/bin:/bin"


def test_un_directorio_repetido_se_rechaza() -> None:
    with pytest.raises(ValidationError, match="repite"):
        _settings(command_runner_path="/usr/bin:/bin:/usr/bin")


@pytest.mark.parametrize(
    "valor",
    [
        "/opt/tools/*/bin",
        "/usr/bin:/opt/node-v?.?/bin",
        "/opt/[abc]/bin",
    ],
)
def test_un_comodin_se_rechaza(valor: str) -> None:
    """El PATH no pasa por una shell: nadie los expande."""
    with pytest.raises(ValidationError, match="comodines"):
        _settings(command_runner_path=valor)


@pytest.mark.parametrize(
    "valor",
    [
        "/opt/cmg-ai-factory/workspaces",
        "/usr/bin:/opt/cmg-ai-factory/workspaces/erp/algun-workspace/bin",
        "/opt/cmg-ai-factory/projects/erp:/usr/bin",
    ],
)
def test_un_directorio_donde_escriben_los_agentes_se_rechaza(valor: str) -> None:
    """Un binario dejado ahí suplantaría a una herramienta legítima."""
    with pytest.raises(ValidationError, match="agentes escriben"):
        _settings(command_runner_path=valor)


def test_la_validacion_no_exige_que_los_directorios_existan() -> None:
    """Estructural, no de máquina: /opt/lo-que-sea/bin es válido aunque no exista."""
    ajustes = _settings(command_runner_path="/opt/no-existe-en-ninguna-parte/bin")

    assert ajustes.command_runner_path == "/opt/no-existe-en-ninguna-parte/bin"


def test_el_valor_por_defecto_es_valido_y_minimo() -> None:
    """Sin `uv` ni Node: esas rutas dependen de la máquina y se declaran fuera."""
    ajustes = _settings()

    assert ajustes.command_runner_path == "/usr/local/bin:/usr/bin:/bin"


# --- El PATH no se hereda ---------------------------------------------------


def test_el_path_del_proceso_hijo_es_exactamente_el_configurado(tmp_path: Path) -> None:
    ejecutor = SandboxedCommandExecutor(path="/usr/bin:/bin", home=tmp_path / "home")

    assert ejecutor._build_env()["PATH"] == "/usr/bin:/bin"  # noqa: SLF001


def test_el_path_del_hijo_no_es_el_del_servidor(tmp_path: Path) -> None:
    ejecutor = SandboxedCommandExecutor(path="/usr/bin:/bin", home=tmp_path / "home")

    assert ejecutor._build_env()["PATH"] != os.environ["PATH"]  # noqa: SLF001


# ===========================================================================
# B. Localización real de herramientas
#
# Con ejecutables ficticios en un directorio temporal. Nada de /home/aifactory,
# nada de versiones de Node, nada que dependa del runner.
# ===========================================================================


@pytest.mark.parametrize("herramienta", HERRAMIENTAS_NECESARIAS)
def test_las_herramientas_necesarias_se_localizan_con_el_path_construido(
    herramienta: str, caja_de_herramientas: Path
) -> None:
    """El mecanismo funciona: con su directorio en el PATH, se encuentran."""
    path_temporal = f"{caja_de_herramientas}:/usr/bin:/bin"

    assert shutil.which(herramienta, path=path_temporal) is not None


@pytest.mark.parametrize("herramienta", HERRAMIENTAS_NECESARIAS)
def test_sin_su_directorio_en_el_path_no_se_localizan(
    herramienta: str, caja_de_herramientas: Path, tmp_path: Path
) -> None:
    """La otra mitad: fuera del PATH, no se encuentran.

    Sin esto, el test anterior pasaría también si `which` encontrara la
    herramienta real del sistema en lugar de la ficticia.
    """
    vacio = tmp_path / "vacio"
    vacio.mkdir()

    assert shutil.which(herramienta, path=str(vacio)) is None


def test_el_path_construido_es_estructuralmente_valido(caja_de_herramientas: Path) -> None:
    """Lo que se le pasaría al runner en producción pasa su propia validación."""
    ajustes = _settings(command_runner_path=f"{caja_de_herramientas}:/usr/bin:/bin")

    assert str(caja_de_herramientas) in ajustes.command_runner_path


def test_el_ejecutor_encuentra_lo_que_hay_en_su_propio_path(
    caja_de_herramientas: Path, tmp_path: Path
) -> None:
    """De extremo a extremo: se lanza de verdad una herramienta ficticia."""
    ejecutor = SandboxedCommandExecutor(path=str(caja_de_herramientas), home=tmp_path / "home")

    resultado = ejecutor.run(CommandInvocation(argv=("uv",), cwd=tmp_path, timeout_seconds=10))

    assert resultado.started is True
    assert resultado.exit_code == 0


def test_el_ejecutor_no_usa_el_path_del_servidor(
    caja_de_herramientas: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un binario que solo está en el PATH del servidor NO debe encontrarse."""
    solo_del_servidor = tmp_path / "solo-servidor"
    solo_del_servidor.mkdir()
    _crear_ejecutable(solo_del_servidor / "herramienta-secreta")

    # Está en el PATH del proceso servidor...
    monkeypatch.setenv("PATH", f"{solo_del_servidor}:{os.environ['PATH']}")

    # ...pero el ejecutor solo mira el suyo.
    ejecutor = SandboxedCommandExecutor(path=str(caja_de_herramientas), home=tmp_path / "home")
    resultado = ejecutor.run(
        CommandInvocation(argv=("herramienta-secreta",), cwd=tmp_path, timeout_seconds=10)
    )

    assert resultado.started is False
    assert resultado.exit_code is None


# ===========================================================================
# Herramienta ausente: fallo seguro
# ===========================================================================


def test_una_herramienta_ausente_da_un_error_sin_rutas(tmp_path: Path) -> None:
    """Ni rutas internas, ni el stderr del sistema, ni el PATH configurado."""
    vacio = tmp_path / "vacio"
    vacio.mkdir()
    ejecutor = SandboxedCommandExecutor(path=str(vacio), home=tmp_path / "home")

    resultado = ejecutor.run(CommandInvocation(argv=("uv",), cwd=tmp_path, timeout_seconds=10))

    assert resultado.started is False
    assert resultado.exit_code is None
    assert resultado.stdout == ""
    assert resultado.stderr == START_FAILURE_MESSAGE

    # El mensaje es nuestro, no del sistema operativo.
    for filtracion in ("/opt/", "/home/", "/usr/", str(tmp_path), "No such file", "errno"):
        assert filtracion not in resultado.stderr


def test_el_mensaje_de_herramienta_ausente_no_nombra_el_binario() -> None:
    """Nombrarlo confirmaría qué hay instalado y qué no en la máquina."""
    assert "uv" not in START_FAILURE_MESSAGE.split()
    assert "npm" not in START_FAILURE_MESSAGE.split()
    assert "/" not in START_FAILURE_MESSAGE


def test_una_herramienta_ausente_no_lanza_excepcion(tmp_path: Path) -> None:
    """Se devuelve un resultado: queda registrado como 'failed', no como un 500."""
    vacio = tmp_path / "vacio"
    vacio.mkdir()
    ejecutor = SandboxedCommandExecutor(path=str(vacio), home=tmp_path / "home")

    resultado = ejecutor.run(
        CommandInvocation(argv=("lo-que-sea",), cwd=tmp_path, timeout_seconds=10)
    )

    assert resultado.timed_out is False
    assert resultado.duration_ms >= 0


def test_una_herramienta_presente_pero_no_ejecutable_falla_igual_de_seguro(
    tmp_path: Path,
) -> None:
    """Existe el fichero pero sin permiso de ejecución: mismo error, sin detalles."""
    directorio = tmp_path / "herramientas"
    directorio.mkdir()
    (directorio / "uv").write_text("no soy ejecutable\n", encoding="utf-8")

    ejecutor = SandboxedCommandExecutor(path=str(directorio), home=tmp_path / "home")
    resultado = ejecutor.run(CommandInvocation(argv=("uv",), cwd=tmp_path, timeout_seconds=10))

    assert resultado.started is False
    assert resultado.stderr == START_FAILURE_MESSAGE


# ===========================================================================
# infra/.env.example: documentación del VPS, no requisito del CI
# ===========================================================================


def _path_documentado() -> str:
    for linea in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if linea.startswith("AFA_COMMAND_RUNNER_PATH="):
            return linea.split("=", 1)[1].strip()
    raise AssertionError("infra/.env.example no documenta AFA_COMMAND_RUNNER_PATH.")


def test_el_ejemplo_documenta_el_path_del_runner() -> None:
    """Que exista la línea, no que sus directorios existan en esta máquina."""
    assert _path_documentado()


def test_el_path_documentado_supera_la_validacion_estructural() -> None:
    """Lo único que se le exige al ejemplo, y se puede comprobar en cualquier sitio.

    **No** se comprueba que localice herramientas: eso depende del VPS, y un
    test que solo pasa allí no comprueba el código sino la máquina. Esa parte se
    cubre en la sección B con ejecutables ficticios.
    """
    ajustes = _settings(command_runner_path=_path_documentado())

    assert ajustes.command_runner_path == _path_documentado()


def test_el_ejemplo_no_mete_el_entorno_virtual_en_el_path() -> None:
    """Vive dentro del árbol del proyecto: no es sitio donde buscar binarios."""
    documentado = _path_documentado()

    assert "venv" not in documentado
    assert "site-packages" not in documentado
