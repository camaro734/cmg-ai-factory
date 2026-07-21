# ADR 0012 — Persistencia opcional en PostgreSQL

- Estado: aceptada
- Fecha: 2026-07-21
- Revisita: [ADR 0003](0003-sin-persistencia-inicial.md) (sin persistencia en el
  scaffold inicial)

## Contexto

El ADR 0003 descartó SQLAlchemy, Alembic y cualquier base de datos en el
scaffold: los únicos datos vivían en `config/projects.yaml`. Desde entonces la
fábrica acumula estado real, hoy repartido en ficheros JSON bajo `state/`:

- ejecuciones (`ExecutionRecord`),
- ejecuciones de agente (`AgentRunRecord`),
- workspaces registrados (`WorkspaceRecord`),
- configuración de proveedores de IA (`AIProviderSettings`),
- auditoría de proveedores (`AIProviderAuditEntry`).

`docker-compose.yml` ya provisiona `postgres:17` (ADR 0003 lo dejó preparado
"para trabajo futuro"), pero el backend no se conectaba. Este ADR conecta ese
Postgres, **sin romper** lo que hoy funciona con JSON.

## Decisión

Añadir **SQLAlchemy 2 + Alembic** y un adaptador PostgreSQL para cada uno de los
cinco puertos anteriores. El backend elige el backend de persistencia por
configuración:

- **`AFA_DATABASE_URL` declarada** → adaptadores PostgreSQL.
- **Sin declarar** → adaptadores JSON, exactamente como hasta ahora (ADR 0003).

Un único punto decide (`app/infrastructure/state/backends.py`); el resto de la
aplicación depende de los puertos y no sabe qué hay detrás (ADR 0001). Los otros
almacenes JSON (command_runs, deliveries, pr_reviews) **no** entran en esta fase
y siguen en ficheros.

### Los puertos NO cambian

Las interfaces del dominio (`ExecutionRegistry`, `AgentRunRegistry`,
`WorkspaceRegistry`, `AIProviderRegistry`, `AIProviderAuditLog`) quedan intactas,
y con ellas las entidades del dominio. Los modelos ORM son **detalle de
infraestructura** (`app/infrastructure/db/models.py`) y la traducción
entidad↔fila vive en cada adaptador. Dos tests estructurales
(`test_execution_no_side_effects.py`, `test_claude_adapter_scope.py`) verifican
que los adaptadores nuevos no amplían el alcance de su componente.

### Sync, no asyncio

**Los cinco puertos son síncronos** (`def save`, `def get`, `def list_all`). Se
usa SQLAlchemy en **modo síncrono** (driver `psycopg` 3), no asyncio, aunque la
petición inicial pedía asyncio. El motivo es concreto y no cosmético:

- Un motor asíncrono obligaría a un puente sync→async en **cada** método de cada
  puerto.
- Ese puente se invoca también desde los endpoints de `ai_providers`, que ya son
  `async def`. Hacer un `run_coroutine_threadsafe(...).result()` sobre el loop en
  el que ya se está ejecutando **deadlockea**; `asyncio.run(...)` desde ese hilo
  **lanza**.
- Mantener los puertos síncronos y el motor síncrono elimina el puente por
  completo. FastAPI ejecuta los endpoints síncronos en su threadpool, y la I/O
  contra un Postgres local es de microsegundos.

Convertir los cinco puertos a `async` era la alternativa "asyncio de verdad",
pero contradice el requisito de no tocar los puertos y multiplicaría el diff
(puertos, adaptadores JSON, casos de uso y endpoints síncronos). Se descartó.

### Convivencia JSON / Postgres

- **Por defecto, JSON.** Un despliegue que no declare `AFA_DATABASE_URL` se
  comporta igual que antes de este ADR, y **ni siquiera importa SQLAlchemy** (el
  import es perezoso; la anotación de tipo va bajo `TYPE_CHECKING`).
- **Mismo contrato.** El adaptador Postgres respeta el comportamiento observable
  del JSON: `save_new` es exclusivo, `update` es atómico, `get`/`list_all`
  descartan un registro que no se pueda reconstruir como entidad válida. Un único
  cuerpo de tests (`test_registry_contracts.py`) se ejecuta contra **ambos**
  backends.
- **La frontera de "lo nuestro" cambia de forma.** En JSON, la marca
  `managed_by` distinguía un registro de la fábrica de uno ajeno caído en el
  mismo directorio. En Postgres esa frontera es la **propia tabla**: no hay
  columna `managed_by`. Sí se conserva `record_version`, para poder evolucionar
  el formato de las columnas JSONB sin migración de esquema.
- **Las credenciales nunca van a la base de datos.** El cofre cifrado
  (`CredentialVault`) sigue en ficheros, y `has_credential` /
  `credential_updated_at` los aporta el cofre, no el registro — igual que con
  JSON. La `AFA_DATABASE_URL` es `SecretStr` (lleva contraseña embebida): no
  aparece en logs, ni en el repr de `Settings`, ni en mensajes de error.

**Enmascarar el error de validación, no solo el campo.** `SecretStr` y un
`model_validator(mode="after")` **no bastan** para lo último: cuando un validador
de pydantic lanza, pydantic guarda el `input` **crudo** (en un `model_validator`,
el dict entero del modelo con la contraseña y las API keys en claro) y lo sirve
por igual por `str(exc)`, `exc.errors()` y `exc.json()`; el enmascarado de
`SecretStr` solo afecta al `repr` del objeto, no a ese `input`, y `str(exc)` solo
lo ocultaba por truncado (incidental y frágil). Por eso todo validador cuyo
`input` pueda contener un secreto no lanza un `ValueError` normal, sino que
construye el error con un `input` fijo y neutro vía `_raise_masked_config_error`
(`app/core/config.py`). Quien toque `config.py` debe seguir usando ese helper en
validadores de campos secretos (o `model_validator`), o reintroducirá la fuga.

### Esquema y migración de datos

- **Esquema por Alembic, a mano.** La aplicación **no** crea tablas al arrancar.
  El operador ejecuta `cd backend && uv run alembic upgrade head` una vez. La URL
  la lee Alembic de `AFA_DATABASE_URL` (nunca del `alembic.ini` versionado).
- **Import de datos existentes, a mano e idempotente.**
  `backend/scripts/import_state_to_postgres.py` copia el JSON de `state/` a
  Postgres. Volver a ejecutarlo no duplica ni falla: un registro ya presente se
  deja intacto. La auditoría, que es de solo-añadir y sin identificador natural
  por línea, se deduplica por la tupla completa (instante, actor, proveedor,
  acción, resultado). El script no borra el JSON de origen: se conserva como
  respaldo hasta que se decida retirarlo.

### Tests

Los tests de contrato del backend Postgres usan **testcontainers** con un
`postgres:17-alpine` efímero (la misma versión que el compose), no SQLite: una
base real evita esconder diferencias de dialecto (JSONB, `timestamptz`, upsert).
Si Docker no está disponible, esos tests se **saltan** (no fallan), de modo que
`make check` no exige un demonio de Docker; los tests del backend JSON y el resto
de la suite corren igual.

## Consecuencias

- La fábrica puede pasar de JSON a Postgres declarando una variable y corriendo
  dos comandos, sin cambio de contrato en la API ni en el dominio.
- Hay dos adaptadores por puerto que mantener en paralelo mientras dure la
  convivencia. El cuerpo de tests compartido acota el coste: un contrato, dos
  backends.
- Aparecen tres dependencias nuevas (SQLAlchemy, Alembic, psycopg) que sí hay que
  mantener y parchear — justo lo que el ADR 0003 quería evitar mientras no
  hubiera persistencia. Ahora la hay.
- El servicio `postgres` del compose deja de estar "en marcha sin que nadie lo
  use": este ADR es la respuesta a esa nota del ADR 0003.
- Queda fuera de esta fase: migrar los almacenes restantes (command_runs,
  deliveries, pr_reviews), asyncio real, y cualquier consulta que aproveche la
  base de datos más allá de reproducir el contrato de los ficheros.
