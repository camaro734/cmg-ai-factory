# CMG AI Factory

Plataforma de ingeniería asistida por IA para los proyectos de CMG Hidráulica.

## Proyectos gestionados

- ERP: finance-agent
- Telemetría: cmg-telematics

## Principios obligatorios

1. Ningún agente trabaja directamente sobre producción.
2. Ningún agente modifica la rama main.
3. Todos los cambios se realizan en ramas ai/*.
4. Ningún despliegue se ejecuta sin aprobación humana.
5. Nunca se muestran ni almacenan secretos en informes.
6. Antes de modificar código deben ejecutarse controles de seguridad.
7. ERP y telemetría utilizan entornos de pruebas independientes.

## Estado

**Scaffold inicial.** La estructura, las dependencias y la configuración están
en su sitio; la funcionalidad de agentes **no está implementada**.

Funciona hoy:

- `GET /health`
- `GET /api/v1/projects` — lectura estática de `config/projects.yaml`
- Validación de configuración al arrancar y logging estructurado

Definido pero sin implementar (stubs): proveedores OpenAI, Claude, Kimi y
GitHub; persistencia de tareas; ejecución de agentes.

Autenticación por API key con roles `admin`, `operator` y `viewer`.

> ⚠️ **Faltan TLS y rate limiting.** La plataforma solo debe escucharse en
> `localhost` hasta que existan. Ver
> [ADR 0002](docs/adr/0002-autenticacion-diferida.md) y
> [ADR 0005](docs/adr/0005-autenticacion-api-keys.md).

## Estructura

```
backend/    FastAPI, arquitectura limpia (domain / application / infrastructure / api)
frontend/   Next.js 15 + TypeScript
infra/      Docker Compose y Dockerfiles de desarrollo
agents/     Definiciones declarativas de agentes (sin motor de ejecución)
config/     Catálogo de proyectos gestionados
docs/       Arquitectura, diseño multi-agente y ADRs
scripts/    Controles de seguridad (preflight)
```

## Arranque rápido

```bash
cp infra/.env.example infra/.env
```

Genera una API key y pégala en `infra/.env`:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

```
AFA_API_KEYS=[{"principal_id":"tu-nombre","role":"admin","key":"<la-clave-generada>"}]
```

El fichero de ejemplo trae un marcador inválido a propósito: **el backend no
arrancará hasta que lo sustituyas**. Es preferible un fallo ruidoso a una clave
de ejemplo funcionando.

```bash
docker compose -f infra/docker-compose.yml up --build
```

Backend en http://localhost:8000, frontend en http://localhost:3000.
Detalle y alternativa sin Docker en [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

### Llamar a la API

```bash
curl -H "X-API-Key: $TU_CLAVE" http://localhost:8000/api/v1/projects
```

Roles: `viewer` solo lee; `operator` y `admin` además pueden planificar. La
clave no debe escribirse en el repositorio, ni en informes, ni en tickets.

## Documentación

- [Arquitectura](docs/ARCHITECTURE.md)
- [Diseño multi-agente](docs/AGENTS_DESIGN.md)
- [Entorno de desarrollo](docs/DEVELOPMENT.md)
- [Política de seguridad](docs/SECURITY_POLICY.md)
- [Reglas para agentes](AGENTS.md)
- [Decisiones de arquitectura (ADR)](docs/adr/)
