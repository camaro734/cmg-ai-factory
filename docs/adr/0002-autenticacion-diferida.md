# ADR 0002 — Autenticación diferida

- Estado: **parcialmente superada** por [ADR 0005](0005-autenticacion-api-keys.md)
- Fecha: 2026-07-18

> **Actualización.** La autenticación ya está implementada (API keys, ADR 0005),
> lo que cubre la condición de salida nº 3 y buena parte de la nº 1. **Este ADR
> sigue abierto**: exponer la plataforma fuera de `127.0.0.1` requiere además
> TLS y rate limiting, que no están implementados.

## Contexto

El scaffold inicial no incluye autenticación ni autorización. Añadirla ahora,
sin casos de uso reales ni modelo de usuarios, implicaría decidir a ciegas sobre
identidades, roles y almacenamiento de sesiones.

## Decisión

Aplazar la autenticación. Mientras tanto, la plataforma se enlaza únicamente a
`127.0.0.1`: `docker-compose.yml` publica backend, frontend y PostgreSQL solo en
loopback.

## Condición de salida (bloqueante)

**La autenticación es obligatoria antes de que ocurra cualquiera de estas cosas:**

1. Enlazar cualquier servicio a una dirección distinta de `127.0.0.1`.
2. Desplegar la plataforma en un VPS o servidor compartido.
3. Que un endpoint dispare acciones de agentes (crear ramas, abrir PRs, gastar
   presupuesto de API).
4. Que la API devuelva algo que no sean los datos estáticos actuales.

El punto 3 es el más importante: en cuanto un endpoint pueda gastar dinero o
escribir en un repositorio, una API abierta es un problema real, no teórico.

## Consecuencias

- No se puede compartir la plataforma con nadie fuera de la máquina local.
- La deuda queda acotada: `api/deps.py` es el único punto donde habrá que
  enganchar la dependencia de autenticación.
- Riesgo: que la condición de salida se ignore. Por eso está repetida en
  `README.md`, `docs/ARCHITECTURE.md`, `docs/DEVELOPMENT.md`, `main.py` y en los
  comentarios de `docker-compose.yml`.
