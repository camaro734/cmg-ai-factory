# ADR 0021 — Las reasignaciones de equipo viven fuera del árbol desplegable

- Estado: aceptada
- Fecha: 2026-08-06
- Revisita: [ADR 0018](0018-equipo-editable.md) (equipo editable),
  [ADR 0017](0017-aprobacion-un-clic-y-autodespliegue.md) (autodespliegue)
- Nota: el número 0020 corresponde al rol Investigador, introducido en la rama
  `ai/feature/rol-investigador`.

## Contexto

El ADR 0018 hizo editable la plantilla de equipo desde el panel y decidió
persistir cada reasignación **reescribiendo el `agents/<rol>/agent.yaml`** del
rol, para mantener los YAML como fuente única de verdad.

Esa decisión chocó con el ADR 0017 en cuanto ambos convivieron en producción:

- Los `agent.yaml` son ficheros **versionados** dentro de `deploy_repo_path`,
  el mismo checkout que el autodespliegue actualiza con `git merge --ff-only
  origin/main`.
- Cada reasignación desde el panel dejaba el árbol de producción **sucio** (se
  observó `agents/reviewer/agent.yaml` modificado sin confirmar).
- En cuanto ese mismo fichero cambie también en `main`, el merge aborta por
  modificación local y el despliegue falla con `PULL_FAILED` — que además no
  hace rollback, porque el fallo ocurre antes de tocar nada.
- Como paliativo, la creación de workspaces tuvo que aprender a **tolerar la
  deriva** de esos ficheros (fix de 2026-07-22 sobre el ADR 0018), una
  excepción que solo existía por culpa de esta escritura.

La causa de fondo: **estado editable en tiempo de ejecución no puede vivir
dentro de un árbol de trabajo que se actualiza con merges fast-forward.**

## Decisión

1. **Los `agent.yaml` vuelven a ser solo la plantilla base**, versionada e
   inmutable en runtime. Nada del backend escribe dentro del repositorio.
2. **Las reasignaciones del panel son estado de runtime** y se guardan donde el
   resto del estado: un único fichero
   `/opt/cmg-ai-factory/state/team/overrides.json`
   (configurable con `AFA_TEAM_OVERRIDES_PATH`), gestionado por el adaptador
   `FileTeamOverrides` con los mismos criterios que los registros JSON de la
   fábrica: escritura atómica, directorio 0700, fichero 0600, marca
   `managed_by`.
3. **El catálogo aplica las reasignaciones al cargar.** `YamlAgentCatalog`
   acepta una fuente de reasignaciones y las aplica por encima de la base en
   cada `reload()`, validando lo mismo que validaría el YAML (proveedor
   conocido, valores sin espacios). Una reasignación inválida o un fichero
   corrupto se descartan con un aviso: el estado de runtime **nunca** impide
   arrancar, porque la base versionada siempre es válida.
4. **La reasignación sigue siendo atómica.** `YamlTeamRoster.reassign` guarda
   el mapa nuevo, recarga el catálogo y reconstruye los agentes de rol; si algo
   falla, restaura el mapa anterior y recarga de vuelta. La auditoría de
   gobernanza (ADR 0016) no cambia.
5. La tolerancia a la deriva de los `agent.yaml` en la creación de workspaces
   **se conserva de momento**, solo para checkouts que aún arrastren deriva de
   la época anterior; puede retirarse cuando ningún entorno la tenga.

## Consecuencias

- El checkout de producción permanece limpio y el `merge --ff-only` del
  autodespliegue ya no puede chocar con la plantilla.
- La "fuente única de verdad" del ADR 0018 se matiza: los YAML son la fuente
  de verdad **de la plantilla base**; el fichero de `state/` lo es **de las
  reasignaciones vigentes**. `GET /api/v1/team` sigue devolviendo el resultado
  efectivo (base + reasignaciones), que es lo que siempre mostró.
- Un backup completo del equipo efectivo exige incluir `state/team/`, igual
  que el resto del estado de runtime.

## Migración operativa

En un checkout que aún tenga `agent.yaml` sucios por la escritura antigua:

1. Anotar los valores vigentes (`git diff agents/`).
2. Restaurar el árbol: `git checkout -- agents/`.
3. Reproducir esas reasignaciones desde el panel (pestaña Equipo), que ya las
   escribe en `state/team/overrides.json`.
