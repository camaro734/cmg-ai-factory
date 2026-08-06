"""El proceso de despliegue no filtra secretos a sus subprocesos.

`afa-deploy.service` arranca con `infra/.env` cargado: API keys, clave maestra
del cofre y contraseña de la base de datos viven en su entorno. Estos tests
fijan el contrato de reparto:

- git, `uv sync` y `npm run build` reciben SOLO el entorno base (PATH, HOME,
  localización) — ni una variable `AFA_*` ni `POSTGRES_*`, porque npm y uv
  ejecutan scripts de dependencias.
- `alembic upgrade head` recibe además las `AFA_*` (su `env.py` carga
  `Settings`), y nada más.
- El healthcheck usa la API key de MENOR privilegio declarada, nunca la
  primera de la lista (que suele ser la de administración).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from pydantic import SecretStr

from app.core.config import ApiKeyEntry
from app.domain.entities.role import Role
from app.domain.ports.deploy_ports import DeployCommand
from app.infrastructure.deploy import runner
from app.infrastructure.deploy.adapters import SubprocessDeployCommandRunner

BASE_ENV = {"PATH": "/usr/bin", "HOME": "/home/aifactory", "LANG": "es_ES.UTF-8"}
ALEMBIC_ENV = {"AFA_DATABASE_URL": "postgresql://x", "AFA_API_KEYS": "[secreto]"}


def _entry(principal: str, role: Role) -> ApiKeyEntry:
    # Las API keys exigen 32 caracteres como mínimo; el relleno mantiene la
    # clave reconocible por principal en las aserciones.
    clave = f"clave-de-{principal}".ljust(32, "x")
    return ApiKeyEntry(principal_id=principal, role=role, key=SecretStr(clave))


class TestRepartoDeEntornos:
    @pytest.fixture
    def capturas(self, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
        """Sustituye `subprocess.run` y captura el `env` de cada llamada."""
        entornos: list[dict[str, str]] = []

        def falso_run(argv, **kwargs):  # type: ignore[no-untyped-def]
            entornos.append(dict(kwargs["env"]))
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        monkeypatch.setattr(subprocess, "run", falso_run)
        return entornos

    @pytest.fixture
    def comandos(self) -> SubprocessDeployCommandRunner:
        return SubprocessDeployCommandRunner(
            repo_path=Path("/repo"),
            backend_path=Path("/repo/backend"),
            frontend_path=Path("/repo/frontend"),
            git_binary="git",
            uv_binary="uv",
            npm_binary="npm",
            default_branch="main",
            env=dict(BASE_ENV),
            alembic_env=dict(ALEMBIC_ENV),
        )

    @pytest.mark.parametrize(
        "comando",
        [
            DeployCommand.CURRENT_COMMIT,
            DeployCommand.FETCH,
            DeployCommand.CHANGED_FILES,
            DeployCommand.PULL,
            DeployCommand.UV_SYNC,
            DeployCommand.NPM_BUILD,
        ],
    )
    def test_todo_menos_alembic_recibe_solo_el_entorno_base(
        self,
        comando: DeployCommand,
        comandos: SubprocessDeployCommandRunner,
        capturas: list[dict[str, str]],
    ) -> None:
        comandos.run(comando)
        assert capturas == [BASE_ENV]

    def test_alembic_recibe_el_entorno_base_mas_las_afa(
        self, comandos: SubprocessDeployCommandRunner, capturas: list[dict[str, str]]
    ) -> None:
        comandos.run(DeployCommand.ALEMBIC_UPGRADE)
        assert capturas == [{**BASE_ENV, **ALEMBIC_ENV}]


class TestEntornosDelRunner:
    def test_el_entorno_base_nunca_incluye_secretos(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Se compara el diccionario COMPLETO contra el esperado, igual que
        hace `test_command_runner`: cualquier variable de más es un fallo."""
        monkeypatch.setenv("PATH", "/usr/bin")
        monkeypatch.setenv("HOME", "/home/aifactory")
        monkeypatch.delenv("LANG", raising=False)
        monkeypatch.delenv("LC_ALL", raising=False)
        monkeypatch.delenv("TZ", raising=False)
        monkeypatch.setenv("AFA_API_KEYS", "[secreto]")
        monkeypatch.setenv("AFA_CREDENTIALS_MASTER_KEY", "secreto")
        monkeypatch.setenv("POSTGRES_PASSWORD", "secreto")

        assert runner._base_env() == {"PATH": "/usr/bin", "HOME": "/home/aifactory"}

    def test_el_entorno_de_alembic_es_solo_las_afa(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AFA_DATABASE_URL", "postgresql://x")
        monkeypatch.setenv("POSTGRES_PASSWORD", "secreto")
        monkeypatch.setenv("OTRA_VARIABLE", "valor")

        entorno = runner._alembic_env()
        assert "AFA_DATABASE_URL" in entorno
        assert all(variable.startswith("AFA_") for variable in entorno)


class TestClaveDelHealthcheck:
    def test_elige_la_de_menor_privilegio(self) -> None:
        claves = [
            _entry("admin", Role.ADMIN),
            _entry("operadora", Role.OPERATOR),
            _entry("panel-viewer", Role.VIEWER),
        ]
        assert runner._healthcheck_api_key(claves) == "clave-de-panel-viewer".ljust(32, "x")

    def test_sin_viewer_elige_operator_antes_que_admin(self) -> None:
        claves = [_entry("admin", Role.ADMIN), _entry("operadora", Role.OPERATOR)]
        assert runner._healthcheck_api_key(claves) == "clave-de-operadora".ljust(32, "x")

    def test_sin_claves_devuelve_none(self) -> None:
        assert runner._healthcheck_api_key([]) is None
