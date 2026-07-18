# Entorno de desarrollo

## Requisitos

- Python 3.12+ y [uv](https://docs.astral.sh/uv/)
- Node.js 22+
- Docker con Compose (opcional)

## Opción A: Docker Compose

```bash
cp infra/.env.example infra/.env      # credenciales ficticias
docker compose -f infra/docker-compose.yml up --build
```

- Backend: http://localhost:8000 (documentación en `/docs`)
- Frontend: http://localhost:3000
- PostgreSQL: `127.0.0.1:5432` — **solo loopback**, nunca expuesto a la red

## Opción B: en local

```bash
# Backend
cd backend
uv sync
uv run uvicorn app.main:app --reload

# Frontend (otra terminal)
cd frontend
npm install
npm run dev
```

## Comprobaciones

```bash
make check      # lint + tipos + tests, backend y frontend
```

O por separado:

```bash
cd backend && uv run ruff check . && uv run mypy app && uv run pytest
cd frontend && npm run lint && npm run typecheck
```

Las mismas comprobaciones corren en CI (`.github/workflows/ci.yml`). **El CI no
despliega nada.**

## Configuración

Los ajustes del backend se leen del entorno con el prefijo `AFA_`:

| Variable | Por defecto | Descripción |
|---|---|---|
| `AFA_ENVIRONMENT` | `development` | `development` \| `test` \| `staging` \| `production` |
| `AFA_LOG_LEVEL` | `INFO` | Nivel de log |
| `AFA_PROJECTS_CONFIG_PATH` | `config/projects.yaml` | Catálogo de proyectos |
| `AFA_CORS_ORIGINS` | `["http://localhost:3000"]` | Orígenes permitidos |

La configuración **se valida al arrancar**. Si `projects.yaml` falta, está mal
formado o declara un proyecto con acceso a producción, el proceso no levanta.

## Antes de tocar cualquier proyecto gestionado

```bash
./scripts/preflight.sh /ruta/al/worktree
```

Y lee `AGENTS.md` y `docs/SECURITY_POLICY.md`. No son opcionales.

## Aviso: la plataforma no tiene autenticación

Solo debe correr en `localhost` mientras esto siga así. Ver
`docs/adr/0002-autenticacion-diferida.md`.
