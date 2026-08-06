# ADR 0011 — Entrega: verificar, commit, push y Pull Request

- Estado: aceptada (escrita a posteriori)
- Fecha de la decisión: 2026-07-19 · Fecha de este documento: 2026-08-06
- Revisita: [ADR 0009](0009-command-runner.md) (verificaciones),
  [ADR 0010](0010-claude-code-adapter.md) (el agente no entrega),
  [ADR 0005](0005-autenticacion-api-keys.md) (permisos)

> Este ADR se escribió después de que la funcionalidad llevara semanas en
> producción: el número 0011 estaba reservado y citado desde el código
> (`delivery_commands.py`, `git_provider.py`, `main.py`...) pero el documento
> nunca llegó a redactarse. Se reconstruye aquí desde el código y sus
> docstrings, que son la fuente de lo que sigue.

## Contexto

El Claude Code Adapter (ADR 0010) deja los cambios en el workspace **sin
commitear a propósito**: el agente no tiene `Bash` ni credenciales de git, y la
revisión humana ocurre sobre un Pull Request. Faltaba el eslabón entre "el
agente terminó" y "hay un PR que revisar": alguien tenía que verificar, hacer
commit, push y abrir el PR — y no podía ser ni el navegador (vería tokens) ni
el propio agente (los límites de `AGENTS.md`).

## Decisión

La **Entrega** es una fase del servidor, posterior al agente, con cuatro pasos
en orden estricto — en cuanto uno falla, los siguientes quedan `SKIPPED`:

1. **Verificar**: los comandos de verificación que el catálogo declara para el
   proyecto, con el mismo ejecutor y las mismas reglas que el Command Runner
   (ADR 0009). Si algo falla, no hay commit ni push ni PR.
2. **Commit**: `git add`/`commit` en el workspace, solo en ramas `ai/*`
   (`is_publishable_branch`).
3. **Push**: a la rama `ai/*` del origin del proyecto.
4. **Pull Request**: se abre con GitHub CLI, sujeto al gating de aprobación.

Decisiones de seguridad que la definen:

- **Las credenciales viven en HOMEs preparados a mano**, nunca en el entorno ni
  en la configuración: la identidad git y su clave ssh en
  `AFA_DELIVERY_GIT_HOME`, y la sesión de `gh auth login` en
  `AFA_DELIVERY_GH_HOME`. La plataforma no conoce ningún token.
- **Desactivada por defecto** (`AFA_DELIVERY_ENABLED`): sin activar, se montan
  stubs sin red y el endpoint responde 409. Activarla sin declarar el binario
  de `gh` impide arrancar.
- **Fuera de alcance, sin excepción**: fusionar el PR, push a la rama
  principal, entregar una ejecución no preparada o sin cambios del agente, y
  ejecutar comandos fuera de `allowed_commands`. Fusionar es de una persona —
  con la excepción posterior y auditada de la aprobación de un clic (ADR 0017).
- La entrega es **síncrona** y su resultado registra qué pasó en cada fase
  (registro `deliveries`, siempre en ficheros JSON).

## Consecuencias

- El ciclo completo petición → PR revisable existe sin que ningún secreto de
  forja pase por el navegador, el agente o el entorno de los subprocesos.
- La revisión automática del PR (`pr_reviews`) y la aprobación de un clic
  (ADR 0017) se construyeron encima de esta fase.
- Deuda saldada con este documento: el código citaba un ADR que no existía.
  La lección queda: **el ADR se escribe con el cambio, no después.**
