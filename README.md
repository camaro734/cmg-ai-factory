# CMG AI Factory

> 🧪 CMG AI Factory está en fase piloto.

Plataforma de ingeniería asistida por IA para los proyectos de CMG Hidráulica.

## Proyectos gestionados

- ERP: finance-agent
- Telemetría: cmg-telematics

## Principios obligatorios

1. Ningún agente trabaja directamente sobre producción.
2. Ningún agente modifica la rama main.
3. Todos los cambios se realizan en ramas ai/*.
4. Ningún despliegue se ejecuta sin aprobación humana. La aprobación puede
   darse por adelantado, tarea a tarea, con "Publicar automáticamente"
   (ADR 0022); el veto de seguridad y las verificaciones no se saltan nunca.
5. Nunca se muestran ni almacenan secretos en informes.
6. Antes de modificar código deben ejecutarse controles de seguridad.
7. ERP y telemetría utilizan entornos de pruebas independientes.

## Estado

Funciona hoy:

- `GET /health` (público) y `GET /api/v1/status` (autenticado)
- **Project Manager**: catálogo de proyectos, detalle, estado Git de solo
  lectura y comandos permitidos
- `POST /api/v1/orchestrator/plan` — planificación determinista, sin LLM
- **Workspace Manager**: crear, listar, consultar y eliminar worktrees `ai/*`
- **Execution Engine**: registrar, aprobar, preparar y cancelar ejecuciones
- **Command Runner**: ejecutar comandos del catálogo en un workspace preparado
- **Claude Code Adapter**: lanzar un agente dentro de un workspace preparado y
  registrar qué cambió
- La ejecución de planes de riesgo bajo ya está disponible desde el panel web
- Validación de configuración al arrancar y logging estructurado

- **Proveedores de IA**: alta, prueba de conexión, rotación y baja de las claves
  (OpenAI, Anthropic, Gemini, Kimi...) **desde el panel de administración**, con
  cifrado AES-GCM en reposo (ver más abajo)
- **Pipeline completo** (ADR 0014): investigación previa opcional, diseño
  aprobable, developer, seguridad, verificaciones, QA, revisor y bucle de
  corrección automática (ADR 0015)
- **Entrega** (ADR 0011): verificar, commit, push y Pull Request, todo en el
  servidor; y **aprobación de un clic con autodespliegue** (ADR 0017)
- **Persistencia opcional en PostgreSQL** (ADR 0012) — activa en producción;
  `command_runs`, `deliveries` y `pr_reviews` siguen siempre en ficheros
- **Plantilla de equipo editable** desde el panel (ADR 0018); las
  reasignaciones viven fuera del árbol desplegable (ADR 0021)
- **Backup diario** de PostgreSQL + `state/` (`infra/BACKUP_SETUP.md`)

El adaptador de Claude requiere declarar `AFA_CLAUDE_BINARY_PATH` y preparar a
mano su sesión OAuth en `/opt/cmg-ai-factory/state/agent-home/.claude`. Sin
eso, el endpoint responde 409. Ninguna credencial se pasa por variables de
entorno. Ver [ADR 0010](docs/adr/0010-claude-code-adapter.md).

El agente **no hace commit, ni push, ni abre Pull Requests, y no tiene `Bash`**:
deja los cambios en el workspace para que los revise una persona. Las
verificaciones se lanzan aparte, con el Command Runner.

Autenticación por API key con roles `admin`, `operator` y `viewer`.

> ⚠️ **La plataforma escucha solo en `localhost`.** En producción, el acceso
> externo pasa por nginx con TLS (Let's Encrypt) y basic auth por delante del
> frontend. **Sigue faltando rate limiting** y autenticación por usuario en el
> panel (hoy una única clave compartida de servidor). Ver
> [ADR 0002](docs/adr/0002-autenticacion-diferida.md) y
> [ADR 0005](docs/adr/0005-autenticacion-api-keys.md).

> ⚠️ **No hay aislamiento de red.** Ni para los comandos del catálogo ni para el
> agente —que además necesita salir a la API de Anthropic para funcionar—. Los
> repositorios y comandos ejecutados deben ser de confianza. Ver
> [ADR 0009](docs/adr/0009-command-runner.md) y
> [ADR 0010](docs/adr/0010-claude-code-adapter.md).

> ⚠️ **Lanzar un agente puede tener la petición HTTP abierta hasta 15 minutos.**
> Cualquier proxy inverso necesitará un timeout de lectura compatible.

## Estructura

```
backend/    FastAPI, arquitectura limpia (domain / application / infrastructure / api)
frontend/   Next.js 15 + TypeScript
infra/      Docker Compose y Dockerfiles de desarrollo
agents/     Definiciones declarativas de agentes (la base de la plantilla de equipo)
config/     Catálogo de proyectos gestionados
docs/       Arquitectura, diseño multi-agente y ADRs
scripts/    Controles de seguridad (preflight) y backup
```

## Arquitectura

Sobre una ejecución ya `prepared`, el caso de uso `RunPipeline` encadena en
segundo plano las fases obligatorias del ciclo de vida completo: preparar el
workspace, un preflight del catálogo, el **developer** (Claude Code Adapter)
que modifica el código, el agente de rol de **seguridad** sobre el diff real
del workspace (un veto detiene el pipeline), las **verificaciones** del
catálogo (lint/typecheck/test/build), el agente de **QA** —una regla
determinista, no un LLM— que evalúa esos resultados, y el agente de rol
**revisor** que redacta el informe final. El pipeline siempre termina en
`awaiting_approval`: solo una persona puede fusionar el Pull Request. Detalle
completo en [ADR 0014](docs/adr/0014-pipeline.md).

Cuando las verificaciones salen en rojo, el pipeline **no muere**: entra un
**bucle de corrección automática** (`AFA_PIPELINE_MAX_REPAIRS`, 2 por defecto)
que reinvoca al developer con los fallos concretos y reintenta, hasta lograr el
verde o agotar las rondas. Un veto de seguridad **nunca** entra al bucle: es una
parada definitiva. Detalle en [ADR 0015](docs/adr/0015-bucle-de-correccion.md).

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

Roles: `viewer` lee el catálogo; `operator` añade estado Git y planificación;
`admin` añade los comandos. La clave no debe escribirse en el repositorio, ni
en informes, ni en tickets.

## Catálogo de proyectos

`config/projects.yaml` es la **única fuente de verdad**: qué proyectos gestiona
la fábrica, dónde están, con qué herramientas se construyen y qué se permite
hacer en cada uno. Se edita a mano y se revisa en el Pull Request; no hay API
para modificarlo.

Al añadir o cambiar un proyecto:

- los comandos son **listas de argumentos** (`[pytest, -q]`), nunca cadenas
- solo se declaran comandos **verificados** en ese repositorio
- una capacidad exige su configuración: `run_tests` sin comando `test` impide
  arrancar
- las rutas deben estar dentro de `/opt/cmg-ai-factory`
- **nunca** se escriben secretos: el fichero está versionado

Detalle en [ADR 0006](docs/adr/0006-project-manager.md).

## Proveedores de IA (claves de LLM)

Las claves de los proveedores (OpenAI, Anthropic, Google Gemini, Kimi,
ElevenLabs, Brave Search) **se gestionan desde el panel de administración**, no
desde `.env`. Un administrador da de alta la clave,
prueba la conexión, la rota o la retira; el secreto se **cifra en el servidor**
(`AFA_CREDENTIALS_MASTER_KEY`) y nunca vuelve al navegador —el panel solo muestra
una pista con los últimos caracteres—. Cada cambio queda en el registro de
auditoría.

El `ProviderResolver` elige la credencial con esta **precedencia**, y lo hace de
forma **perezosa** (en cada llamada), así que dar de alta, rotar, activar o
desactivar una clave desde el panel **surte efecto sin reiniciar el backend**:

1. **Panel** — la credencial cifrada, si el proveedor está dado de alta y
   **activo**. Es la vía normal.
2. **Entorno** — `AFA_OPENAI_API_KEY` / `AFA_ANTHROPIC_API_KEY` como
   **respaldo/bootstrap** (por ejemplo, para arrancar antes de configurar el
   cofre, o si aún no hay clave maestra). Ver `infra/.env.example`.
3. **Stub ruidoso** — si no hay ninguna, cualquier uso falla con un error claro
   en vez de en silencio.

En una instalación normal, `.env` **no lleva ninguna clave de LLM**: basta
declarar `AFA_CREDENTIALS_MASTER_KEY` (para poder cifrar) y gestionar el resto
desde el panel. Las variables `AFA_*_API_KEY` quedan solo como respaldo.

## Documentación

- [Arquitectura](docs/ARCHITECTURE.md)
- [Diseño multi-agente](docs/AGENTS_DESIGN.md)
- [Entorno de desarrollo](docs/DEVELOPMENT.md)
- [Política de seguridad](docs/SECURITY_POLICY.md)
- [Reglas para agentes](AGENTS.md)
- [Decisiones de arquitectura (ADR)](docs/adr/)
