"""`GitHubCliProvider` de extremo a extremo, contra un `gh` de mentira.

No hay red ni GitHub de verdad en esta suite: `binary_path` apunta a un
script que se comporta como `gh` (mismos argumentos, misma forma de salida),
para poder comprobar qué `argv` construye el adaptador y cómo interpreta su
salida, sin hablar con ninguna forja real.
"""

from __future__ import annotations

import asyncio
import stat
from pathlib import Path

import pytest

from app.domain.ports.git_provider import PullRequest
from app.domain.ports.git_publisher import GitPublishError
from app.infrastructure.git.github_cli_provider import GitHubCliProvider

REPOSITORIO = "git@github-erp:cmg-hidraulica/erp.git"
RAMA = "ai/task/entrega"
BASE = "main"
TITULO = "[AI] Cambios de la ejecución exec--x--0123456789ab"
CUERPO = "Cuerpo determinista del Pull Request."


def _script_ejecutable(path: Path, cuerpo: str) -> Path:
    path.write_text(f"#!/usr/bin/env python3\n{cuerpo}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return path


@pytest.fixture
def gh_home(tmp_path: Path) -> Path:
    return tmp_path / "gh-home"


# --- Pull Request: camino feliz --------------------------------------------


def _fake_gh_pr_create(tmp_path: Path) -> Path:
    return _script_ejecutable(
        tmp_path / "gh",
        """
import sys
argv = sys.argv[1:]
if argv[:2] == ["pr", "create"]:
    print("https://github.com/cmg-hidraulica/erp/pull/42")
    sys.exit(0)
sys.exit(1)
""",
    )


def test_open_pull_request_devuelve_numero_url_titulo_y_rama(tmp_path: Path, gh_home: Path) -> None:
    proveedor = GitHubCliProvider(
        binary_path=_fake_gh_pr_create(tmp_path), home=gh_home, path="/usr/bin:/bin"
    )

    pr = asyncio.run(
        proveedor.open_pull_request(REPOSITORIO, branch=RAMA, base=BASE, title=TITULO, body=CUERPO)
    )

    assert pr == PullRequest(
        number=42, url="https://github.com/cmg-hidraulica/erp/pull/42", title=TITULO, branch=RAMA
    )


def test_open_pull_request_pasa_owner_repo_no_el_alias_ssh(tmp_path: Path, gh_home: Path) -> None:
    """El alias SSH ('github-erp') no significa nada para la API: solo owner/repo."""
    script = _script_ejecutable(
        tmp_path / "gh",
        """
import sys
argv = sys.argv[1:]
assert "--repo" in argv
repo = argv[argv.index("--repo") + 1]
assert repo == "cmg-hidraulica/erp", repo
assert "github-erp" not in " ".join(argv)
print("https://github.com/cmg-hidraulica/erp/pull/7")
""",
    )
    proveedor = GitHubCliProvider(binary_path=script, home=gh_home, path="/usr/bin:/bin")

    pr = asyncio.run(
        proveedor.open_pull_request(REPOSITORIO, branch=RAMA, base=BASE, title=TITULO, body=CUERPO)
    )
    assert pr.number == 7


# --- Pull Request: fallos ---------------------------------------------------


def test_open_pull_request_falla_si_gh_no_existe(tmp_path: Path, gh_home: Path) -> None:
    """Binario ausente o sesión no preparada: fallo genérico, sin rutas."""
    proveedor = GitHubCliProvider(
        binary_path=tmp_path / "no-existe-gh", home=gh_home, path="/usr/bin:/bin"
    )

    with pytest.raises(GitPublishError) as error:
        asyncio.run(
            proveedor.open_pull_request(
                REPOSITORIO, branch=RAMA, base=BASE, title=TITULO, body=CUERPO
            )
        )

    assert str(tmp_path) not in str(error.value)


def test_open_pull_request_falla_si_gh_rechaza(tmp_path: Path, gh_home: Path) -> None:
    """`gh` termina con error: no autenticado, sin permisos, PR ya existe..."""
    script = _script_ejecutable(
        tmp_path / "gh",
        """
import sys
sys.stderr.write("gh: token de acceso invalido o caducado\\n")
sys.exit(1)
""",
    )
    proveedor = GitHubCliProvider(binary_path=script, home=gh_home, path="/usr/bin:/bin")

    with pytest.raises(GitPublishError) as error:
        asyncio.run(
            proveedor.open_pull_request(
                REPOSITORIO, branch=RAMA, base=BASE, title=TITULO, body=CUERPO
            )
        )

    assert "token" not in str(error.value)


def test_open_pull_request_falla_si_la_salida_no_es_reconocible(
    tmp_path: Path, gh_home: Path
) -> None:
    script = _script_ejecutable(tmp_path / "gh", "print('esto no es una URL de Pull Request')")
    proveedor = GitHubCliProvider(binary_path=script, home=gh_home, path="/usr/bin:/bin")

    with pytest.raises(GitPublishError):
        asyncio.run(
            proveedor.open_pull_request(
                REPOSITORIO, branch=RAMA, base=BASE, title=TITULO, body=CUERPO
            )
        )


def test_open_pull_request_rechaza_un_repositorio_con_formato_invalido(
    tmp_path: Path, gh_home: Path
) -> None:
    proveedor = GitHubCliProvider(
        binary_path=_fake_gh_pr_create(tmp_path), home=gh_home, path="/usr/bin:/bin"
    )

    with pytest.raises(GitPublishError):
        asyncio.run(
            proveedor.open_pull_request(
                "https://github.com/no/es-formato-ssh",
                branch=RAMA,
                base=BASE,
                title=TITULO,
                body=CUERPO,
            )
        )


# --- create_branch -----------------------------------------------------------


def test_create_branch_pide_el_sha_de_base_y_crea_la_referencia(
    tmp_path: Path, gh_home: Path
) -> None:
    script = _script_ejecutable(
        tmp_path / "gh",
        """
import sys
argv = sys.argv[1:]
if argv[0] == "api" and argv[1].endswith("/git/ref/heads/main"):
    print("abc1234")
    sys.exit(0)
if argv[0] == "api" and argv[1].endswith("/git/refs"):
    assert "ref=refs/heads/ai/task/entrega" in argv
    assert "sha=abc1234" in argv
    sys.exit(0)
sys.exit(1)
""",
    )
    proveedor = GitHubCliProvider(binary_path=script, home=gh_home, path="/usr/bin:/bin")

    asyncio.run(proveedor.create_branch(REPOSITORIO, RAMA, BASE))


def test_create_branch_falla_si_no_se_puede_resolver_la_base(tmp_path: Path, gh_home: Path) -> None:
    script = _script_ejecutable(tmp_path / "gh", "import sys\nsys.exit(1)")
    proveedor = GitHubCliProvider(binary_path=script, home=gh_home, path="/usr/bin:/bin")

    with pytest.raises(GitPublishError):
        asyncio.run(proveedor.create_branch(REPOSITORIO, RAMA, BASE))


# --- Nunca fusiona -----------------------------------------------------------


def test_fusionar_llama_a_gh_pr_merge_con_el_metodo(tmp_path: Path, gh_home: Path) -> None:
    """La fusión la dispara la aprobación de un admin (ADR 0017), vía `gh pr merge`."""
    script = _script_ejecutable(
        tmp_path / "gh",
        """
import sys
argv = sys.argv[1:]
assert argv[:2] == ["pr", "merge"], argv
assert "7" in argv
assert "--merge" in argv
print("ok")
""",
    )
    proveedor = GitHubCliProvider(binary_path=script, home=gh_home, path="/usr/bin:/bin")
    asyncio.run(proveedor.merge_pull_request(REPOSITORIO, number=7, method="merge"))


def test_fusionar_con_metodo_desconocido_no_llama_al_binario(tmp_path: Path, gh_home: Path) -> None:
    proveedor = GitHubCliProvider(
        binary_path=tmp_path / "no-existe-gh", home=gh_home, path="/usr/bin:/bin"
    )
    with pytest.raises(GitPublishError):
        asyncio.run(proveedor.merge_pull_request(REPOSITORIO, number=7, method="octopus"))


def test_cerrar_comenta_el_motivo_y_cierra(tmp_path: Path, gh_home: Path) -> None:
    script = _script_ejecutable(
        tmp_path / "gh",
        """
import sys
argv = sys.argv[1:]
if argv[:2] == ["pr", "comment"]:
    assert "--body" in argv
    sys.exit(0)
if argv[:2] == ["pr", "close"]:
    print("cerrado")
    sys.exit(0)
sys.exit(1)
""",
    )
    proveedor = GitHubCliProvider(binary_path=script, home=gh_home, path="/usr/bin:/bin")
    asyncio.run(proveedor.close_pull_request(REPOSITORIO, number=7, comment="No procede"))
