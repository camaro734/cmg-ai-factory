# ADR 0005 — Autenticación mediante API keys

- Estado: aceptada
- Fecha: 2026-07-18

## Contexto

`POST /api/v1/orchestrator/plan` acepta texto libre y clasifica riesgos, y
`GET /api/v1/projects` expone rutas del ERP y de telemetría. Hasta ahora ambos
eran públicos, con la única defensa de escuchar solo en `127.0.0.1`.

El [ADR 0002](0002-autenticacion-diferida.md) fijó la autenticación como
condición bloqueante antes de exponer la plataforma. Este ADR cubre esa
condición; **no cierra el 0002**, que sigue abierto por TLS y rate limiting.

## Decisión

API key en la cabecera `X-API-Key`, con identidades y roles declarados en la
variable de entorno `AFA_API_KEYS` en formato JSON:

```
AFA_API_KEYS='[{"principal_id":"...","role":"admin","key":"..."}]'
```

Roles: `admin`, `operator`, `viewer`. Permisos implementados: `read:projects`
(los tres roles) y `create:plan` (solo `operator` y `admin`).

Sin JWT, sin OAuth, sin cookies, sin sesiones, sin base de datos.

### Por qué API keys para v1

1. **Proporcionado al riesgo**: instalación interna, en loopback, con un puñado
   de identidades conocidas. OAuth/OIDC exige un proveedor de identidad que no
   existe todavía.
2. **Auditable de un vistazo**: quién tiene acceso se lee en una variable de
   entorno, no en una base de datos ni en un servicio externo.
3. **Sin criptografía propia**: solo `hmac.compare_digest` de la biblioteca
   estándar.
4. **Sin estado**: nada que migrar cuando llegue la persistencia.

### Decisiones de diseño

- **Protegido por defecto**: la dependencia de autenticación se declara en el
  router de `/api/v1`, así que un endpoint nuevo nace cerrado. Abrirlo exige
  sacarlo del router, lo que se ve en el diff.
- **401 idéntico** falte la credencial o sea desconocida: distinguirlos
  confirmaría a un atacante qué claves existen.
- **Sin salida anticipada** al comparar: el bucle recorre todas las entradas
  configuradas siempre, para no filtrar por tiempo la posición de una clave ni
  cuántas hay.
- **`SecretStr`** para las claves, y validación de longitud en modo `after`,
  porque un validador de campo haría que pydantic incluyese la clave en claro en
  el mensaje de error.
- **`/health` público** y reducido a `{"status":"ok"}`: lo consume el healthcheck
  de Docker. La versión y el entorno se mudaron a `GET /api/v1/status`, que sí
  requiere autenticación.

## Limitaciones

Conocidas y aceptadas para esta versión:

1. **Una clave es un portador**: quien la tiene, es esa identidad. No hay
   segundo factor ni vinculación a origen.
2. **Sin caducidad**: una clave vale hasta que se retira del entorno a mano.
3. **Sin revocación inmediata**: la configuración se lee al arrancar, así que
   retirar una clave exige reiniciar el proceso.
4. **Autorización sin contexto de proyecto**: un `operator` puede planificar
   sobre cualquier proyecto. Suficiente mientras haya un solo equipo.
5. **Sin rate limiting**: fuera de alcance. Con claves de 256 bits la fuerza
   bruta no es realista, pero no hay defensa frente a un cliente abusivo.
6. **Sin TLS**: en loopback no hace falta; fuera de loopback, la clave viajaría
   en claro. **Es bloqueante antes de cualquier exposición en red.**

## Rotación

El formato admite varias entradas, así que se rota sin cortar servicio:

1. Añadir una entrada nueva para el mismo `principal_id` con sufijo
   (`carlos-2`) y una clave recién generada.
2. Migrar los clientes a la clave nueva.
3. Retirar la entrada antigua y reiniciar.

Sin automatismo: es deliberado mientras haya pocas identidades. Rotación
recomendada al menos anual, y **de inmediato** ante cualquier sospecha de fuga.

## Almacenamiento

La clave vive únicamente en el entorno del proceso, alimentado desde
`infra/.env`, que está en `.gitignore`. `infra/.env.example` contiene un
marcador deliberadamente inválido —menos de 32 caracteres— para que una
instalación mal configurada **no arranque** en lugar de arrancar con una clave
de ejemplo conocida.

Riesgo residual asumido: en esta máquina corren agentes autónomos, y la clave en
claro está en el entorno del proceso. `AGENTS.md` ya prohíbe a los agentes leer
o mostrar variables de entorno. Se valoró guardar hashes SHA-256 en lugar de las
claves; se descartó para v1 por simplicidad y porque permite validar la longitud
mínima. **Si algún día el entorno deja de ser de confianza, este es el primer
cambio a hacer.**

## Condición para migrar a OAuth/OIDC o identidad corporativa

Cuando se cumpla cualquiera de estas:

1. Más de ~10 identidades, o rotación de personas frecuente.
2. Acceso de gente ajena al equipo de plataforma.
3. Necesidad de SSO, MFA o de revocación inmediata.
4. Requisito de auditoría que exija trazabilidad por persona física, no por
   clave.
5. Exposición de la plataforma fuera de la red interna.

Migrar debería ser sustituir el adaptador de `Authenticator`: el dominio y los
endpoints trabajan con `AuthenticatedPrincipal`, no con claves.

## Consecuencias

**A favor**: los endpoints sensibles dejan de ser públicos; la superficie de
ataque se reduce a una cabecera; la autorización queda expresada en una tabla de
permisos verificable con tests.

**En contra**: gestión manual de credenciales; sin revocación inmediata; una
clave filtrada da acceso completo al rol hasta que alguien la retire.
