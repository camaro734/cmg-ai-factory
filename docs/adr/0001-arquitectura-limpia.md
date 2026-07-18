# ADR 0001 — Arquitectura limpia en el backend

- Estado: aceptada
- Fecha: 2026-07-18

## Contexto

La plataforma debe integrarse con varios proveedores de IA (OpenAI, Claude,
Kimi) y con GitHub. Ninguna de esas integraciones existe todavía, y es muy
probable que cambien: modelos, precios y APIs se mueven rápido.

## Decisión

Estructurar el backend en cuatro capas —`domain`, `application`,
`infrastructure`, `api`— con las dependencias apuntando siempre hacia dentro.
Los proveedores externos se modelan como puertos (interfaces abstractas) en
`domain/ports`, y las integraciones concretas viven en `infrastructure`.

## Consecuencias

**A favor**

- Cambiar de proveedor de LLM es escribir un adaptador, no reescribir la lógica.
- El dominio se prueba sin red, sin base de datos y sin credenciales.
- Las reglas de seguridad se codifican como invariantes de las entidades, donde
  no se pueden sortear.

**En contra**

- Más indirección de la que un CRUD pequeño necesitaría.
- Hay que mantener el mapeo entre schemas de la API y entidades del dominio.

Se asume el coste: el valor de la plataforma está precisamente en la parte que
cambiará más (proveedores de IA).
