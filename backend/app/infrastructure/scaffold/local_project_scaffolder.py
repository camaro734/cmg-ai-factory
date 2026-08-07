"""Adaptador que escribe el scaffold de un proyecto nuevo en disco.

Genera el stack estándar de la fábrica (FastAPI + Next.js, Python 3.12 / Node
22, `uv` + `npm`), recortado a lo que la plantilla elegida declare. Escribe
SOLO dentro de `root/<slug>`, un directorio nuevo: si ya existe, rechaza sin
tocar nada (ver `ProjectScaffolder`).

`factory.config.yaml` es el registro versionado del proyecto (queda dentro de
SU propio repositorio, no en el de la plataforma): describe stack, versiones y
la URL pública del remoto, y deja constancia explícita de que las credenciales
NO viven ahí — se leen del cofre en tiempo de ejecución, nunca se escriben en
un fichero del proyecto generado.
"""

from __future__ import annotations

from pathlib import Path

from app.core.exceptions import ConflictError
from app.domain.entities.project_scaffold import NewProjectRequest
from app.domain.ports.project_scaffolder import ProjectScaffolder

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600

SCAFFOLD_EXISTS_MESSAGE = "Ya existe un directorio de scaffold para ese proyecto."


class LocalProjectScaffolder(ProjectScaffolder):
    def __init__(self, root: Path) -> None:
        # No se toca el disco al construir: la raíz se crea, si falta, al
        # generar el primer scaffold (mismo criterio que los registros JSON).
        self._root = root

    def generate(self, request: NewProjectRequest, *, repository_url: str | None) -> Path:
        target = self._root / request.slug
        if target.exists():
            raise ConflictError(SCAFFOLD_EXISTS_MESSAGE)

        target.mkdir(parents=True, mode=DIRECTORY_MODE)

        for relative_path, content in _render_files(request, repository_url=repository_url).items():
            path = target / relative_path
            path.parent.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
            path.write_text(content, encoding="utf-8")
            path.chmod(FILE_MODE)

        return target


def _render_files(request: NewProjectRequest, *, repository_url: str | None) -> dict[str, str]:
    files: dict[str, str] = {}

    if request.stack.has_backend:
        files.update(_backend_files(request))
    if request.stack.has_frontend:
        files.update(_frontend_files(request))

    files[".gitignore"] = _gitignore(request)
    files["README.md"] = _readme(request)
    files["docker-compose.yml"] = _docker_compose(request)
    files["factory.config.yaml"] = _factory_config(request, repository_url=repository_url)
    files[".github/workflows/ci.yml"] = _ci_workflow(request)

    return files


def _backend_files(request: NewProjectRequest) -> dict[str, str]:
    return {
        "backend/pyproject.toml": f"""[project]
name = "{request.slug}"
version = "0.1.0"
description = {request.description!r}
requires-python = ">={request.python_version}"
dependencies = [
    "fastapi>=0.115",
    "uvicorn[standard]>=0.30",
    "pydantic-settings>=2.6",
]

[dependency-groups]
dev = [
    "pytest>=8.0",
    "ruff>=0.11",
    "mypy>=1.10",
    "httpx>=0.27",
]

[tool.ruff]
line-length = 100

# Proyecto-aplicación, no librería: no se construye wheel. Con hatchling, el
# build fallaba porque el paquete vive en `app/` y no coincide con el nombre
# del proyecto (lo descubrió el primer proyecto real, red-1, el 2026-08-07).
[tool.uv]
package = false
""",
        "backend/Dockerfile": f"""FROM python:{request.python_version}-slim
WORKDIR /app
COPY pyproject.toml ./
RUN pip install --no-cache-dir uv && uv sync --no-dev
COPY app ./app
CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
""",
        "backend/app/__init__.py": "",
        "backend/app/config.py": f'''"""Configuración de {request.name}."""

from __future__ import annotations

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_name: str = "{request.name}"
    environment: str = "development"
''',
        "backend/app/main.py": f'''"""Punto de entrada de {request.name}.

Generado por CMG AI Factory (scaffold del stack estándar: FastAPI + Next.js,
Python {request.python_version} / Node {request.node_version}).
"""

from __future__ import annotations

from fastapi import FastAPI

from app.config import Settings

settings = Settings()

app = FastAPI(title=settings.app_name)


@app.get("/health")
def health() -> dict[str, str]:
    return {{"status": "ok"}}
''',
        "backend/tests/__init__.py": "",
        # Un test de humo desde el minuto uno: sin él, `pytest` sale con
        # código 5 ("no tests ran") y la verificación `test` del catálogo
        # marcaría el proyecto recién nacido como roto.
        "backend/tests/test_health.py": f'''"""Prueba de arranque de {request.name}: /health responde."""

from fastapi.testclient import TestClient

from app.main import app


def test_health_responde_ok() -> None:
    with TestClient(app) as client:
        respuesta = client.get("/health")

    assert respuesta.status_code == 200
    assert respuesta.json() == {{"status": "ok"}}
''',
    }


def _frontend_files(request: NewProjectRequest) -> dict[str, str]:
    return {
        "frontend/package.json": f"""{{
  "name": "{request.slug}-frontend",
  "version": "0.1.0",
  "private": true,
  "engines": {{
    "node": ">={request.node_version}"
  }},
  "scripts": {{
    "dev": "next dev",
    "build": "next build",
    "start": "next start",
    "lint": "next lint"
  }},
  "dependencies": {{
    "next": "^15.0.0",
    "react": "^19.0.0",
    "react-dom": "^19.0.0"
  }},
  "devDependencies": {{
    "typescript": "^5.5.0",
    "@types/node": "^22.0.0",
    "@types/react": "^19.0.0"
  }}
}}
""",
        "frontend/Dockerfile": f"""FROM node:{request.node_version}-slim
WORKDIR /app
COPY package.json ./
RUN npm install
COPY . .
RUN npm run build
CMD ["npm", "start"]
""",
        "frontend/src/app/page.tsx": f"""export default function Home() {{
  return (
    <main>
      <h1>{request.name}</h1>
      <p>Scaffold generado por CMG AI Factory.</p>
    </main>
  );
}}
""",
        "frontend/src/app/layout.tsx": f"""export const metadata = {{
  title: "{request.name}",
}};

export default function RootLayout({{ children }}: {{ children: React.ReactNode }}) {{
  return (
    <html lang="es">
      <body>{{children}}</body>
    </html>
  );
}}
""",
    }


def _gitignore(request: NewProjectRequest) -> str:
    lines = ["*.pyc", "__pycache__/", ".env", ".DS_Store"]
    if request.stack.has_backend:
        lines += [".venv/", "backend/.venv/"]
    if request.stack.has_frontend:
        lines += ["node_modules/", "frontend/.next/", "frontend/node_modules/"]
    return "\n".join(lines) + "\n"


def _readme(request: NewProjectRequest) -> str:
    return f"""# {request.name}

{request.description or "Proyecto generado por CMG AI Factory."}

Scaffold del stack estándar de la fábrica: FastAPI + Next.js, Python
{request.python_version} / Node {request.node_version}. Ver `factory.config.yaml`
para el registro de este proyecto.
"""


def _docker_compose(request: NewProjectRequest) -> str:
    services: list[str] = []
    if request.stack.has_backend:
        services.append('  backend:\n    build: ./backend\n    ports:\n      - "8000:8000"\n')
    if request.stack.has_frontend:
        services.append('  frontend:\n    build: ./frontend\n    ports:\n      - "3000:3000"\n')
    cuerpo = "\n".join(services) if services else "  {}\n"
    return f"services:\n{cuerpo}"


def _factory_config(request: NewProjectRequest, *, repository_url: str | None) -> str:
    """El registro versionado del proyecto, DENTRO de su propio repositorio.

    Nunca lleva credenciales: la línea final lo deja explícito para quien lea
    el fichero, y es literal — nada se sustituye ahí. `capabilities` y
    `allowed_commands` reflejan lo que la persona que creó el proyecto declaró
    en el formulario, con el mismo formato que `config/projects.yaml` (ver
    ADR 0006), para que incorporar este proyecto al catálogo de la fábrica sea
    solo copiar y pegar este bloque.
    """
    repo_line = repository_url if repository_url is not None else "(pendiente de crear)"

    capabilities_block = (
        "\n".join(f"  - {capability.value}" for capability in sorted(request.capabilities))
        if request.capabilities
        else "  []"
    )

    if request.commands.commands:
        commands_lines: list[str] = []
        for command in request.commands.commands:
            argv_literal = ", ".join(_yaml_string(token) for token in command.argv)
            commands_lines.append(f"  {command.name.value}:")
            commands_lines.append(f"    workdir: {_yaml_string(command.workdir)}")
            commands_lines.append(f"    argv: [{argv_literal}]")
        commands_block = "\n".join(commands_lines)
    else:
        commands_block = "  {}"

    return f"""# Registro del proyecto para CMG AI Factory.
# Generado automáticamente al crear el proyecto. No contiene credenciales.
project: {request.slug}
name: "{request.name}"
stack: {request.stack.value}
python_version: "{request.python_version}"
node_version: "{request.node_version}"
repository: {repo_line}
repo_visibility: {request.repo_visibility.value}

capabilities:
{capabilities_block}

allowed_commands:
{commands_block}

# Las credenciales necesarias (por ejemplo, para operar el repositorio remoto)
# se leen del cofre de la fábrica en tiempo de ejecución. Nunca se guardan aquí.
"""


def _yaml_string(value: str) -> str:
    """Cadena YAML entre comillas dobles, escapando solo lo imprescindible."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _ci_workflow(request: NewProjectRequest) -> str:
    steps: list[str] = []
    if request.stack.has_backend:
        steps.append(
            f"""      - name: Backend (Python {request.python_version})
        run: |
          cd backend
          pip install uv
          uv sync
          uv run ruff check .
          uv run pytest -q
"""
        )
    if request.stack.has_frontend:
        steps.append(
            f"""      - name: Frontend (Node {request.node_version})
        run: |
          cd frontend
          npm ci
          npm run lint
          npm run build
"""
        )
    cuerpo = "\n".join(steps)
    return f"""name: CI

on:
  pull_request:
  push:
    branches: [main]

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
{cuerpo}"""
