"""Endpoints de plantilla y modelos (ADR 0018): lectura, edición y permisos.

Estas pruebas montan la aplicación real sobre una copia temporal de `agents/`
(para no tocar el repositorio) y sustituyen el registro y el cofre por dobles que
declaran qué proveedores están activos con credencial, ya que el cofre por defecto
está desactivado. La disponibilidad de proveedor y la recarga en caliente se
ejercitan de extremo a extremo; el fichero YAML se escribe y se relee de verdad.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.domain.entities.ai_provider import AIProviderId, default_settings
from app.domain.entities.role import Role
from app.domain.ports.credential_vault import CredentialMetadata
from app.domain.ports.governance_audit_log import GovernanceAction
from app.domain.ports.provider_model_catalog import ModelInfo, ProviderModelCatalogError
from app.main import create_app

REPO_AGENTS = Path(__file__).resolve().parents[2] / "agents"
SECRET_SENTINEL = "SECRET-do-not-leak"


class _FakeRegistry:
    def __init__(self, enabled: set[AIProviderId]) -> None:
        self._enabled = enabled

    def get(self, provider_id: AIProviderId):  # noqa: ANN201
        base = default_settings(provider_id, now=datetime.now(UTC), actor="test")
        return replace(base, enabled=provider_id in self._enabled)

    def list_all(self):  # noqa: ANN201
        return ()

    def save(self, settings) -> None:  # noqa: ANN001
        raise AssertionError("no se guarda el registro al reasignar")


class _FakeVault:
    def __init__(self, with_credential: set[AIProviderId]) -> None:
        self._with = with_credential

    def store(self, provider_id, secret, *, now) -> None: ...  # noqa: ANN001

    def read(self, provider_id):  # noqa: ANN001, ANN201
        return SECRET_SENTINEL if provider_id in self._with else None

    def metadata(self, provider_id) -> CredentialMetadata:  # noqa: ANN001
        return CredentialMetadata(has_credential=provider_id in self._with, updated_at=None)

    def delete(self, provider_id) -> None: ...  # noqa: ANN001


class _FakeModelCatalog:
    def __init__(self, models: tuple[ModelInfo, ...] | None, *, fail: bool = False) -> None:
        self._models = models or ()
        self._fail = fail

    async def list_models(self, provider_id, *, credential, base_url, timeout_seconds):  # noqa: ANN001, ANN201
        assert credential == SECRET_SENTINEL  # el cofre entregó la credencial
        if self._fail:
            raise ProviderModelCatalogError("boom")
        return self._models


@pytest.fixture
def team_app(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, api_keys: dict[Role, str]
) -> Iterator[SimpleNamespace]:
    agents = tmp_path / "agents"
    shutil.copytree(REPO_AGENTS, agents)
    monkeypatch.setenv(
        "AFA_API_KEYS",
        json.dumps(
            [
                {"principal_id": f"test-{role.value}", "role": role.value, "key": key}
                for role, key in api_keys.items()
            ]
        ),
    )
    monkeypatch.setenv("AFA_AGENTS_CONFIG_DIR", str(agents))
    # Las reasignaciones de runtime (ADR 0021) también se aíslan en tmp: la
    # prueba reasigna de verdad y no debe tocar el estado compartido.
    monkeypatch.setenv("AFA_TEAM_OVERRIDES_PATH", str(tmp_path / "state" / "team.json"))
    # Aísla la auditoría de gobernanza en tmp: la prueba escribe entradas reales y
    # no debe tocar el log compartido de /opt/cmg-ai-factory/state.
    monkeypatch.setenv("AFA_GOVERNANCE_AUDIT_LOG_PATH", str(tmp_path / "state" / "governance"))
    app = create_app()
    # gemini y anthropic: activos y con credencial. openai: activo pero SIN credencial.
    app.state.ai_provider_registry = _FakeRegistry(
        {AIProviderId.GOOGLE_GEMINI, AIProviderId.ANTHROPIC, AIProviderId.OPENAI}
    )
    app.state.credential_vault = _FakeVault({AIProviderId.GOOGLE_GEMINI, AIProviderId.ANTHROPIC})
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, app=app, agents=agents)


def _auth(role: Role, api_keys: dict[Role, str]) -> dict[str, str]:
    return {"X-API-Key": api_keys[role]}


# --- Lectura ----------------------------------------------------------------


def test_get_team_returns_real_catalog(
    team_app: SimpleNamespace, api_keys: dict[Role, str]
) -> None:
    response = team_app.client.get("/api/v1/team", headers=_auth(Role.ADMIN, api_keys))
    assert response.status_code == 200
    roles = {r["role"]: r for r in response.json()["roles"]}
    assert set(roles) == {
        "cto",
        "developer",
        "qa",
        "reviewer",
        "security",
        "designer",
        "researcher",
    }
    assert roles["reviewer"]["provider"] == "gemini"
    # Seguridad volvió a anthropic tras el episodio de gpt-5.6 (2026-07-23): este
    # test refleja el catálogo real versionado, y cambia con él.
    assert roles["security"]["provider"] == "anthropic"
    assert roles["qa"]["provider"] == "kimi"
    # El Diseñador (ADR 0019) sale solo del catálogo real, editable como los demás.
    assert roles["designer"]["provider"] == "anthropic"
    assert roles["designer"]["provider_locked"] is False
    assert roles["designer"]["execution"] == "llm_provider"
    assert roles["developer"]["provider_locked"] is True
    assert roles["reviewer"]["provider_locked"] is False
    assert roles["developer"]["execution"] == "claude_code_adapter"
    assert roles["reviewer"]["execution"] == "llm_provider"
    # Ninguna respuesta contiene nada sensible.
    assert SECRET_SENTINEL not in response.text


def test_operator_can_read_team(team_app: SimpleNamespace, api_keys: dict[Role, str]) -> None:
    response = team_app.client.get("/api/v1/team", headers=_auth(Role.OPERATOR, api_keys))
    assert response.status_code == 200


def test_viewer_cannot_read_team(team_app: SimpleNamespace, api_keys: dict[Role, str]) -> None:
    # El viewer se mantiene mínimo (solo proyectos): no tiene READ_TEAM.
    response = team_app.client.get("/api/v1/team", headers=_auth(Role.VIEWER, api_keys))
    assert response.status_code == 403


def test_anonymous_cannot_read_team(team_app: SimpleNamespace) -> None:
    assert team_app.client.get("/api/v1/team").status_code == 401


# --- Edición ----------------------------------------------------------------


def test_admin_reassign_reflects_live_and_audits(
    team_app: SimpleNamespace, api_keys: dict[Role, str]
) -> None:
    response = team_app.client.put(
        "/api/v1/team/reviewer",
        json={"provider": "gemini", "model": "gemini-3.1-flash"},
        headers=_auth(Role.ADMIN, api_keys),
    )
    assert response.status_code == 200
    assert response.json()["model"] == "gemini-3.1-flash"

    # Recarga en caliente: un GET nuevo ya lo refleja, sin reiniciar.
    again = team_app.client.get("/api/v1/team", headers=_auth(Role.ADMIN, api_keys))
    reviewer = next(r for r in again.json()["roles"] if r["role"] == "reviewer")
    assert reviewer["model"] == "gemini-3.1-flash"

    # El YAML versionado NO se toca (ADR 0021): la reasignación es estado de
    # runtime y el árbol desplegable queda limpio.
    texto = (team_app.agents / "reviewer" / "agent.yaml").read_text(encoding="utf-8")
    assert "model: gemini-3.1-flash" not in texto

    # Y quedó auditado en gobernanza.
    entries = team_app.app.state.governance_audit_log.list_all()
    roster_entries = [e for e in entries if e.action is GovernanceAction.ROSTER_UPDATED]
    assert len(roster_entries) == 1
    assert roster_entries[0].chosen_option == "gemini/gemini-3.1-flash"


def test_operator_cannot_reassign(team_app: SimpleNamespace, api_keys: dict[Role, str]) -> None:
    response = team_app.client.put(
        "/api/v1/team/reviewer",
        json={"provider": "gemini", "model": "x"},
        headers=_auth(Role.OPERATOR, api_keys),
    )
    assert response.status_code == 403


def test_developer_provider_is_locked(team_app: SimpleNamespace, api_keys: dict[Role, str]) -> None:
    locked = team_app.client.put(
        "/api/v1/team/developer",
        json={"provider": "openai", "model": "gpt-5.6"},
        headers=_auth(Role.ADMIN, api_keys),
    )
    assert locked.status_code == 422

    # Pero el modelo sí puede cambiar dentro de anthropic.
    ok = team_app.client.put(
        "/api/v1/team/developer",
        json={"provider": "anthropic", "model": "claude-sonnet-4-7"},
        headers=_auth(Role.ADMIN, api_keys),
    )
    assert ok.status_code == 200
    assert ok.json()["model"] == "claude-sonnet-4-7"


def test_provider_without_credential_is_rejected(
    team_app: SimpleNamespace, api_keys: dict[Role, str]
) -> None:
    # openai está activo pero sin credencial en el cofre falso.
    response = team_app.client.put(
        "/api/v1/team/security",
        json={"provider": "openai", "model": "gpt-5.6"},
        headers=_auth(Role.ADMIN, api_keys),
    )
    assert response.status_code == 422
    assert "credencial" in response.json()["detail"]


def test_unknown_role_is_not_found(team_app: SimpleNamespace, api_keys: dict[Role, str]) -> None:
    response = team_app.client.put(
        "/api/v1/team/nope",
        json={"provider": "gemini", "model": "x"},
        headers=_auth(Role.ADMIN, api_keys),
    )
    assert response.status_code == 404


# --- Selector de modelos ----------------------------------------------------


def test_list_models_success(team_app: SimpleNamespace, api_keys: dict[Role, str]) -> None:
    team_app.app.state.provider_model_catalog = _FakeModelCatalog(
        (ModelInfo(id="gemini-3.1-pro-preview", display_name="Gemini 3.1 Pro"),)
    )
    response = team_app.client.get(
        "/api/v1/providers/google_gemini/models", headers=_auth(Role.ADMIN, api_keys)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is True
    assert body["models"][0]["id"] == "gemini-3.1-pro-preview"
    assert SECRET_SENTINEL not in response.text


def test_list_models_failure_degrades(team_app: SimpleNamespace, api_keys: dict[Role, str]) -> None:
    team_app.app.state.provider_model_catalog = _FakeModelCatalog(None, fail=True)
    response = team_app.client.get(
        "/api/v1/providers/google_gemini/models", headers=_auth(Role.ADMIN, api_keys)
    )
    assert response.status_code == 200
    assert response.json() == {"available": False, "models": []}


def test_list_models_unavailable_without_credential(
    team_app: SimpleNamespace, api_keys: dict[Role, str]
) -> None:
    # openai no tiene credencial en el cofre falso: ni siquiera se llama al catálogo.
    response = team_app.client.get(
        "/api/v1/providers/openai/models", headers=_auth(Role.ADMIN, api_keys)
    )
    assert response.status_code == 200
    assert response.json() == {"available": False, "models": []}


def test_list_models_requires_admin(team_app: SimpleNamespace, api_keys: dict[Role, str]) -> None:
    response = team_app.client.get(
        "/api/v1/providers/google_gemini/models", headers=_auth(Role.OPERATOR, api_keys)
    )
    assert response.status_code == 403
