"""Tests de scripts/preflight.sh.

IMPORTANTE: este fichero NO debe contener literalmente ningún patrón peligroso.
Si los escribiéramos aquí, el preflight los detectaría y volvería a avisar
siempre sobre este repositorio. Los patrones se extraen del propio script en
tiempo de ejecución, así que además cualquier patrón nuevo que se añada a
scripts/preflight.sh queda cubierto por estos tests automáticamente.

Todos los tests operan sobre repositorios Git desechables en tmp_path. Nunca
tocan los proyectos ERP ni telemetría, ni ningún repositorio real.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PREFLIGHT = REPO_ROOT / "scripts" / "preflight.sh"

GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}

# Número mínimo de patrones que esperamos encontrar. Sirve de guarda: si el
# parser dejara de funcionar devolvería una lista vacía y los tests
# parametrizados se saltarían en silencio, aparentando estar en verde.
MIN_EXPECTED_PATTERNS = 5


def _extract_dangerous_patterns(script: Path) -> list[str]:
    """Lee el bloque DANGEROUS_PATTERNS=( ... ) del script y devuelve sus cadenas."""
    source = script.read_text(encoding="utf-8")
    block = re.search(r"DANGEROUS_PATTERNS=\((.*?)\n\)", source, re.DOTALL)
    if block is None:
        return []
    return re.findall(r'"([^"]+)"', block.group(1))


DANGEROUS_PATTERNS = _extract_dangerous_patterns(PREFLIGHT)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        env={**os.environ, **GIT_IDENTITY},
    )


def _make_repo(tmp_path: Path, branch: str = "ai/test/scaffold") -> Path:
    """Repositorio de pruebas aislado con un commit y la rama indicada."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "README.md").write_text("repositorio de pruebas\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "inicial")
    _git(repo, "checkout", "-qb", branch)
    return repo


def _commit_file(repo: Path, relative_path: str, content: str) -> None:
    target = repo / relative_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "fichero de prueba")


def _run(repo: Path, *, fake_user: str | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if fake_user is not None:
        # Se antepone un 'whoami' falso al PATH para poder probar la guarda de
        # root sin necesitar privilegios reales.
        fake_bin = repo.parent / "fakebin"
        fake_bin.mkdir(exist_ok=True)
        whoami = fake_bin / "whoami"
        whoami.write_text(f"#!/bin/sh\necho {fake_user}\n", encoding="utf-8")
        whoami.chmod(0o755)
        env["PATH"] = f"{fake_bin}:{env['PATH']}"

    return subprocess.run(
        [str(PREFLIGHT), str(repo)],
        capture_output=True,
        text=True,
        env=env,
    )


# --- El parser -------------------------------------------------------------


def test_el_parser_encuentra_los_patrones_declarados() -> None:
    """Guarda: sin esto, un parser roto haría que los tests siguientes no prueben nada."""
    assert len(DANGEROUS_PATTERNS) >= MIN_EXPECTED_PATTERNS
    assert all(p.strip() for p in DANGEROUS_PATTERNS)


# --- Guardas de ejecución --------------------------------------------------


def test_bloquea_ejecucion_como_root(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)

    result = _run(repo, fake_user="root")

    assert result.returncode == 1
    assert "BLOQUEADO" in result.stdout


def test_bloquea_rama_que_no_empieza_por_ai(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, branch="feature/algo")

    result = _run(repo)

    assert result.returncode == 1
    assert "BLOQUEADO" in result.stdout
    assert "ai/*" in result.stdout


def test_acepta_rama_ai(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, branch="ai/feat/algo")

    result = _run(repo)

    assert result.returncode == 0
    assert "BLOQUEADO" not in result.stdout


# --- Detección de patrones -------------------------------------------------


@pytest.mark.parametrize("pattern", DANGEROUS_PATTERNS)
def test_cada_patron_declarado_se_detecta(tmp_path: Path, pattern: str) -> None:
    """Todo patrón del script debe detectarse en un fichero versionado ajeno."""
    repo = _make_repo(tmp_path)
    _commit_file(repo, "deploy.sh", f"# {pattern}\n")

    result = _run(repo)

    assert "AVISO: se ha detectado referencia peligrosa" in result.stdout
    assert pattern in result.stdout
    assert "PRECAUCIÓN" in result.stdout


def test_no_se_detecta_a_si_mismo(tmp_path: Path) -> None:
    """El script contiene los patrones: no debe dispararse por su propio contenido."""
    repo = _make_repo(tmp_path)
    (repo / "scripts").mkdir()
    shutil.copy(PREFLIGHT, repo / "scripts" / "preflight.sh")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "copia del preflight")

    result = _run(repo)

    assert result.returncode == 0
    assert "referencia peligrosa" not in result.stdout
    assert "No se han encontrado los patrones básicos de producción." in result.stdout


def test_la_exclusion_no_silencia_coincidencias_reales(tmp_path: Path) -> None:
    """Con el preflight presente, una referencia real fuera de él sigue detectándose."""
    repo = _make_repo(tmp_path)
    (repo / "scripts").mkdir()
    shutil.copy(PREFLIGHT, repo / "scripts" / "preflight.sh")
    _commit_file(repo, "deploy.sh", f"# {DANGEROUS_PATTERNS[0]}\n")

    result = _run(repo)

    assert DANGEROUS_PATTERNS[0] in result.stdout
    assert "PRECAUCIÓN" in result.stdout


def test_contenido_inocuo_no_genera_alerta(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    _commit_file(
        repo,
        "backup.sh",
        "# copia de seguridad local\nrsync --archive ./origen ./destino\n",
    )

    result = _run(repo)

    assert result.returncode == 0
    assert "referencia peligrosa" not in result.stdout
    assert "No se han encontrado los patrones básicos de producción." in result.stdout


# --- Regresión sobre este mismo repositorio --------------------------------


def test_este_repositorio_no_dispara_ninguna_alerta(tmp_path: Path) -> None:
    """Regresión: los ficheros de la plataforma deben mantenerse limpios.

    Se copian los ficheros versionados (y los no ignorados) a un repositorio
    desechable en una rama ai/*, porque ejecutar el preflight directamente sobre
    el repositorio real fallaría en CI al estar sobre main. Es una operación de
    solo lectura sobre el árbol de trabajo.
    """
    listing = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )

    repo = _make_repo(tmp_path)
    for relative in listing.stdout.splitlines():
        source = REPO_ROOT / relative
        if not source.is_file():
            continue
        destination = repo / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(source, destination)

    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "copia de la plataforma")

    result = _run(repo)

    assert "referencia peligrosa" not in result.stdout, (
        "Algún fichero de la plataforma contiene un patrón peligroso literal. "
        "No amplíes la exclusión del preflight: obtén el patrón en tiempo de ejecución."
    )
