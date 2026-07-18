"""Tests de la política de comandos.

Los comandos del catálogo son datos: nada los ejecuta en este hito. Aun así se
validan, porque el catálogo se edita a mano.
"""

from __future__ import annotations

import pytest

from app.domain.entities.project_command import CommandName, ProjectCommand, ProjectCommandSet
from app.domain.exceptions import DomainValidationError
from app.domain.services.command_policy import validate_command


def _command(*argv: str, workdir: str = ".") -> ProjectCommand:
    return ProjectCommand(name=CommandName.TEST, argv=argv, workdir=workdir)


# --- Comandos válidos ------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ("pytest", "-q"),
        ("uv", "run", "pytest", "-q"),
        ("npm", "run", "lint"),
        ("npx", "tsc", "--noEmit"),
        ("docker", "compose", "config", "-q"),
        ("git", "status", "--porcelain"),
    ],
)
def test_comandos_legitimos_se_aceptan(argv: tuple[str, ...]) -> None:
    validate_command(_command(*argv))


# --- Estructura ------------------------------------------------------------


def test_argv_vacio_se_rechaza() -> None:
    with pytest.raises(DomainValidationError, match="argumentos"):
        _command()


def test_argumento_en_blanco_se_rechaza() -> None:
    with pytest.raises(DomainValidationError, match="vacíos"):
        _command("pytest", "   ")


def test_workdir_absoluto_se_rechaza() -> None:
    with pytest.raises(DomainValidationError, match="relativo"):
        _command("pytest", workdir="/opt/cmg-ai-factory")


def test_workdir_con_salto_de_directorio_se_rechaza() -> None:
    with pytest.raises(DomainValidationError, match=r"\.\."):
        _command("pytest", workdir="../otro-proyecto")


def test_comandos_duplicados_se_rechazan() -> None:
    with pytest.raises(DomainValidationError, match="duplicados"):
        ProjectCommandSet((_command("pytest"), _command("pytest", "-q")))


# --- Política de seguridad -------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ("sudo", "pytest"),
        ("su", "-c", "pytest"),
        ("doas", "pytest"),
    ],
)
def test_escalada_de_privilegios_se_rechaza(argv: tuple[str, ...]) -> None:
    with pytest.raises(DomainValidationError, match="binario prohibido"):
        validate_command(_command(*argv))


@pytest.mark.parametrize("binario", ["rm", "dd", "mkfs", "shred", "chmod", "kill"])
def test_binarios_destructivos_se_rechazan(binario: str) -> None:
    with pytest.raises(DomainValidationError, match="binario prohibido"):
        validate_command(_command(binario, "-rf", "algo"))


@pytest.mark.parametrize("binario", ["curl", "wget", "ssh", "scp", "rsync", "nc"])
def test_binarios_de_red_se_rechazan(binario: str) -> None:
    with pytest.raises(DomainValidationError, match="binario prohibido"):
        validate_command(_command(binario, "algo"))


@pytest.mark.parametrize("binario", ["bash", "sh", "zsh", "eval", "exec"])
def test_interpretes_de_shell_se_rechazan(binario: str) -> None:
    with pytest.raises(DomainValidationError, match="binario prohibido"):
        validate_command(_command(binario, "-c", "algo"))


@pytest.mark.parametrize(
    "token",
    [
        "pytest;ls",
        "pytest|tee",
        "pytest&&ls",
        "pytest>salida.txt",
        "pytest<entrada",
        "a$(b)",
        "a`b`",
    ],
)
def test_metacaracteres_de_shell_se_rechazan(token: str) -> None:
    with pytest.raises(DomainValidationError, match="metacaracteres"):
        validate_command(_command(token))


def test_salto_de_linea_se_rechaza() -> None:
    with pytest.raises(DomainValidationError, match="metacaracteres"):
        validate_command(_command("pytest\nrm -rf /"))


@pytest.mark.parametrize("token", ["$HOME", "${SECRET}", "--path=$PWD"])
def test_interpolacion_de_variables_se_rechaza(token: str) -> None:
    with pytest.raises(DomainValidationError, match="variables de entorno"):
        validate_command(_command("pytest", token))


@pytest.mark.parametrize(
    "token",
    ["API_KEY=abc123def456", "GITHUB_TOKEN=ghp_xxxx", "DB_PASSWORD=secreta", "SECRET_KEY=zzz"],
)
def test_secretos_incrustados_se_rechazan(token: str) -> None:
    with pytest.raises(DomainValidationError, match="secreto"):
        validate_command(_command("pytest", token))


def test_el_mensaje_de_error_no_repite_el_secreto() -> None:
    secreto = "API_KEY=valor-que-no-debe-aparecer"

    with pytest.raises(DomainValidationError) as error:
        validate_command(_command("pytest", secreto))

    assert "valor-que-no-debe-aparecer" not in str(error.value)


def test_ruta_absoluta_como_binario_se_rechaza() -> None:
    with pytest.raises(DomainValidationError, match="ruta absoluta"):
        validate_command(_command("/usr/bin/pytest"))


def test_ruta_absoluta_como_argumento_se_rechaza() -> None:
    with pytest.raises(DomainValidationError, match="ruta absoluta"):
        validate_command(_command("pytest", "/opt/cmg-ai-factory/projects/erp"))


@pytest.mark.parametrize(
    "subcomando",
    ["push", "pull", "fetch", "clone", "reset", "clean", "checkout", "commit", "worktree"],
)
def test_subcomandos_de_git_que_escriben_o_usan_red_se_rechazan(subcomando: str) -> None:
    with pytest.raises(DomainValidationError, match="subcomando de git"):
        validate_command(_command("git", subcomando))


def test_subcomandos_de_git_de_lectura_se_aceptan() -> None:
    validate_command(_command("git", "status", "--porcelain"))
    validate_command(_command("git", "rev-parse", "HEAD"))
