"""El PATH del Command Runner: validación, aislamiento y fallo seguro (ADR 0009).

El PATH es la lista de sitios donde el sistema busca el binario de un comando.
Si se hereda del servidor, un comando del catálogo puede alcanzar cualquier
herramienta que el usuario `aifactory` tenga instalada; si admite rutas
relativas, se resuelve contra el directorio de trabajo —es decir, contra un
workspace donde un agente puede escribir— y cualquier fichero ejecutable de ahí
se convierte en un binario candidato.

De ahí que se declare, se valide **al arrancar** y no se herede nunca.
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

#: Herramientas que deben poder localizarse con el PATH documentado.
#:
#: `pytest`, `ruff` y `mypy` NO están: viven en el entorno virtual del proyecto
#: y se invocan como `uv run pytest`, que los resuelve desde ahí. Meter
#: `backend/.venv/bin` en el PATH sería añadir un directorio que está dentro del
#: workspace a la lista de sitios donde se buscan binarios.
HERRAMIENTAS_EN_PATH = ("uv", "python3", "node", "npm", "npx")

#: Y estas se alcanzan a través de `uv run`, no del PATH.
HERRAMIENTAS_VIA_UV = ("pytest", "ruff", "mypy")


def _settings(**overrides: object) -> Settings:
    """Ajustes válidos salvo por lo que el test quiera romper."""
    return Settings(
        api_keys=[{"principal_id": "test", "role": "admin", "key": "k" * 40}],  # type: ignore[arg-type]
        **overrides,  # type: ignore[arg-type]
    )


# --- Validación al arrancar -------------------------------------------------


def test_el_path_se_valida_al_construir_los_ajustes() -> None:
    """No al usarse: un PATH inválido debe impedir que el proceso levante."""
    ajustes = _settings(command_runner_path="/usr/local/bin:/usr/bin:/bin")

    assert ajustes.command_runner_path == "/usr/local/bin:/usr/bin:/bin"


def test_un_path_vacio_se_rechaza() -> None:
    with pytest.raises(ValidationError, match="no puede estar vacío"):
        _settings(command_runner_path="")


def test_un_path_de_solo_separadores_se_rechaza() -> None:
    """'::' son tres entradas vacías, que POSIX interpreta como el cwd."""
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


def test_el_directorio_actual_se_rechaza_explicitamente() -> None:
    with pytest.raises(ValidationError, match="directorio actual"):
        _settings(command_runner_path="/usr/bin:.")


def test_las_entradas_vacias_intermedias_se_descartan() -> None:
    """'/usr/bin::/bin' lleva un cwd implícito en medio. Se limpia."""
    ajustes = _settings(command_runner_path="/usr/bin::/bin:")

    assert ajustes.command_runner_path == "/usr/bin:/bin"


# --- El PATH documentado encuentra lo que tiene que encontrar ---------------


def _path_documentado() -> str:
    """Lee AFA_COMMAND_RUNNER_PATH de infra/.env.example.

    El fichero versionado es la fuente: así, si alguien documenta un PATH que ya
    no sirve en este servidor, lo dice la suite y no un despliegue fallido.
    """
    for linea in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if linea.startswith("AFA_COMMAND_RUNNER_PATH="):
            return linea.split("=", 1)[1].strip()
    raise AssertionError("infra/.env.example no documenta AFA_COMMAND_RUNNER_PATH.")


def test_el_path_documentado_es_valido() -> None:
    """Portable: la validación no depende de que existan los directorios."""
    ajustes = _settings(command_runner_path=_path_documentado())

    assert ajustes.command_runner_path == _path_documentado()


@pytest.mark.parametrize("herramienta", HERRAMIENTAS_EN_PATH)
def test_las_herramientas_necesarias_se_localizan_con_el_path_documentado(
    herramienta: str,
) -> None:
    """En esta máquina, el PATH documentado debe bastar para encontrarlas.

    Se omite —no se falla— si el directorio no existe: en otra máquina el PATH
    correcto es otro, y este test comprueba el de este servidor.
    """
    documentado = _path_documentado()
    if not any(Path(d).is_dir() for d in documentado.split(":")):
        pytest.skip("El PATH documentado no corresponde a esta máquina.")

    assert shutil.which(herramienta, path=documentado) is not None, (
        f"'{herramienta}' no se encuentra con el PATH documentado en "
        f"infra/.env.example. Añade su directorio, con su motivo."
    )


@pytest.mark.parametrize("herramienta", HERRAMIENTAS_VIA_UV)
def test_las_herramientas_del_entorno_virtual_no_van_en_el_path(herramienta: str) -> None:
    """Se alcanzan con `uv run`, no con el PATH.

    El entorno virtual vive DENTRO del árbol del proyecto. Meterlo en el PATH
    convertiría cualquier ejecutable escrito ahí en un binario candidato.
    """
    documentado = _path_documentado()

    assert "venv" not in documentado
    assert shutil.which(herramienta, path=documentado) is None


def test_el_path_documentado_no_incluye_directorios_escribibles_por_agentes() -> None:
    """Ni el workspace, ni el repositorio, ni el área de trabajo de la fábrica."""
    documentado = _path_documentado()

    for prohibido in ("/opt/cmg-ai-factory/workspaces", "/opt/cmg-ai-factory/projects", "."):
        assert prohibido not in documentado.split(":")


# --- No se hereda el PATH del servidor -------------------------------------


def test_el_ejecutor_usa_el_path_configurado_y_no_el_del_servidor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un binario que solo está en el PATH del servidor NO debe encontrarse."""
    solo_del_servidor = tmp_path / "solo-servidor"
    solo_del_servidor.mkdir()
    _crear_ejecutable(solo_del_servidor / "herramienta-secreta")

    # Está en el PATH del proceso servidor...
    monkeypatch.setenv("PATH", f"{solo_del_servidor}:{os.environ['PATH']}")

    # ...pero no en el del ejecutor.
    ejecutor = SandboxedCommandExecutor(path="/usr/local/bin:/usr/bin:/bin", home=tmp_path / "home")
    resultado = ejecutor.run(
        CommandInvocation(argv=("herramienta-secreta",), cwd=tmp_path, timeout_seconds=5)
    )

    assert resultado.started is False
    assert resultado.exit_code is None


def test_el_ejecutor_encuentra_lo_que_hay_en_su_propio_path(tmp_path: Path) -> None:
    """La otra mitad: con el directorio en su PATH, sí lo encuentra."""
    directorio = tmp_path / "herramientas"
    directorio.mkdir()
    _crear_ejecutable(directorio / "herramienta-propia")

    ejecutor = SandboxedCommandExecutor(path=str(directorio), home=tmp_path / "home")
    resultado = ejecutor.run(
        CommandInvocation(argv=("herramienta-propia",), cwd=tmp_path, timeout_seconds=5)
    )

    assert resultado.started is True
    assert resultado.exit_code == 0


def test_el_path_del_proceso_hijo_es_exactamente_el_configurado(tmp_path: Path) -> None:
    ejecutor = SandboxedCommandExecutor(path="/usr/bin:/bin", home=tmp_path / "home")

    assert ejecutor._build_env()["PATH"] == "/usr/bin:/bin"  # noqa: SLF001


# --- Herramienta ausente: fallo seguro -------------------------------------


def test_una_herramienta_ausente_da_un_error_sin_rutas(tmp_path: Path) -> None:
    """Ni rutas internas, ni stderr del sistema, ni el PATH configurado."""
    ejecutor = SandboxedCommandExecutor(path="/usr/bin:/bin", home=tmp_path / "home")

    resultado = ejecutor.run(
        CommandInvocation(argv=("binario-que-no-existe-xyz",), cwd=tmp_path, timeout_seconds=5)
    )

    assert resultado.started is False
    assert resultado.stderr == START_FAILURE_MESSAGE
    assert resultado.stdout == ""

    # El mensaje es nuestro: sin rutas, sin nombre de binario, sin errno.
    for filtracion in ("/opt/", "/home/", "/usr/", str(tmp_path), "No such file", "errno"):
        assert filtracion not in resultado.stderr


def test_el_mensaje_de_herramienta_ausente_no_nombra_el_binario() -> None:
    """Nombrarlo confirmaría qué hay instalado y qué no en la máquina."""
    assert "uv" not in START_FAILURE_MESSAGE.split()
    assert "npm" not in START_FAILURE_MESSAGE.split()
    assert "/" not in START_FAILURE_MESSAGE


def test_una_herramienta_ausente_no_deja_el_registro_a_medias(tmp_path: Path) -> None:
    """Se devuelve un resultado, no una excepción: queda registrado como fallo."""
    ejecutor = SandboxedCommandExecutor(path=str(tmp_path / "vacio"), home=tmp_path / "home")

    resultado = ejecutor.run(
        CommandInvocation(argv=("lo-que-sea",), cwd=tmp_path, timeout_seconds=5)
    )

    assert resultado.duration_ms >= 0
    assert resultado.timed_out is False


def _crear_ejecutable(ruta: Path) -> None:
    """Un ejecutable mínimo que sale con 0. Sin shell por parte del test.

    El shebang lleva la ruta absoluta del intérprete a propósito: con
    `/usr/bin/env python3` dependería del PATH del proceso hijo, que es
    justamente lo que estos tests manipulan.
    """
    ruta.write_text(f"#!{sys.executable}\nraise SystemExit(0)\n", encoding="utf-8")
    ruta.chmod(ruta.stat().st_mode | stat.S_IXUSR)
