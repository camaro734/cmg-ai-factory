# ADR 0022 — Publicación automática opcional, decidida por tarea

- Estado: aceptada
- Fecha: 2026-08-06
- Revisita: [ADR 0014](0014-pipeline.md) (pipeline),
  [ADR 0017](0017-aprobacion-un-clic-y-autodespliegue.md) (aprobación de un clic),
  [ADR 0019](0019-rol-disenador-y-fase-de-diseno.md) y
  [ADR 0020](0020-rol-investigador-y-fase-de-investigacion.md) (fases aprobables),
  [ADR 0016](0016-gobernanza-de-bloqueos.md) (auditoría)

## Contexto

El primer día de uso real del pipeline dejó dos evidencias: funciona de
principio a fin (con su bucle de corrección incluido), y sus **hasta tres
pausas humanas** — investigación, diseño y el "Aprobar y publicar" final — son
demasiada ceremonia para el uso cotidiano de un equipo de una persona. El
administrador pidió poder hacer cambios "sin tanto rollo".

A la vez, el principio 4 del README ("ningún despliegue sin aprobación
humana") existe por buenas razones, y las verificaciones, el veto del agente
de seguridad y el bucle de corrección no son negociables.

## Decisión

1. **La aprobación humana se mueve al principio, no desaparece.** Al lanzar
   una tarea, quien la crea puede marcar **"Publicar automáticamente"**
   (`auto_publish`, por ejecución, por defecto `false`). Marcarla ES la
   decisión humana: se toma por adelantado, con el riesgo del plan a la vista,
   y queda persistida en la ejecución y visible en la interfaz.
2. **Con `auto_publish`, el pipeline corre de principio a fin.** Las fases de
   investigación y diseño se ejecutan igual (el informe se audita, el mockup
   se genera), pero al quedar en espera se aprueban solas; y al terminar en
   verde, la publicación final (fusionar el Pull Request y, en la fábrica,
   autodesplegar) se dispara sola.
3. **Los caminos son EXACTAMENTE los mismos que a mano.** La continuación
   automática invoca los mismos casos de uso que los botones del panel
   (`approve_research`, `approve_design`, `ApproveDelivery`), con la identidad
   del creador de la ejecución como aprobador y la MISMA auditoría de
   gobernanza (ADR 0016). No hay un atajo paralelo que mantener ni auditar.
4. **Lo que no cambia**: el veto de seguridad detiene el pipeline igual
   (también el de la auditoría de investigación); un fallo de verificaciones
   agota el bucle de corrección y termina en `failed`; y si la continuación
   automática fallara por cualquier motivo, la ejecución queda en su pausa de
   siempre, esperando a la persona — nunca peor que el comportamiento manual.
5. **Sin marcar la casilla, nada cambia**: el flujo con pausas de hoy sigue
   siendo el comportamiento por defecto.

## Consecuencias

- El principio 4 del README se matiza: la aprobación humana puede darse **al
  lanzar** en vez de al final. El README lo recoge.
- `auto_publish` viaja del panel al backend como preferencia del usuario en la
  creación de la ejecución (como `unblocked`), se persiste (JSON y Postgres,
  con migración) y se expone en la API para que la interfaz muestre que la
  tarea publicará sola.
- La cadena de continuación vive en el pipeline como un colofón de cada tramo
  en segundo plano: al soltar los bloqueos, si la ejecución quedó en una pausa
  y tiene `auto_publish`, se invoca la aprobación correspondiente.
