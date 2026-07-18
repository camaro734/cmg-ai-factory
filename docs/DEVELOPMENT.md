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
export AFA_API_KEYS='[{"principal_id":"local","role":"admin","key":"<genera-una-clave>"}]'
uv run uvicorn app.main:create_app --factory --reload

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
| `AFA_API_KEYS` | — (**obligatorio**) | Identidades y roles, en JSON |

Genera cada clave con `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`
y guárdala en tu gestor de contraseñas. Mínimo 32 caracteres. Nunca en el
repositorio. Ver [ADR 0005](adr/0005-autenticacion-api-keys.md).

La configuración **se valida al arrancar**. Si `projects.yaml` falta, está mal
formado o declara un proyecto con acceso a producción, el proceso no levanta.

## Antes de tocar cualquier proyecto gestionado

```bash
./scripts/preflight.sh /ruta/al/worktree
```

Y lee `AGENTS.md` y `docs/SECURITY_POLICY.md`. No son opcionales.

## Aviso: faltan TLS y rate limiting

La autenticación ya existe (API keys, [ADR 0005](adr/0005-autenticacion-api-keys.md)),
pero sin TLS la clave viajaría en claro fuera de loopback, y sin rate limiting no
hay defensa frente a un cliente abusivo. La plataforma solo debe escucharse en
`localhost` hasta que ambos existan. Ver
[ADR 0002](adr/0002-autenticacion-diferida.md).
