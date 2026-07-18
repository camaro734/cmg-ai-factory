# Reglas para agentes

## Prohibiciones

- No acceder a bases de datos de producción.
- No ejecutar migraciones sin aprobación explícita.
- No ejecutar despliegues.
- No utilizar credenciales reales.
- No modificar main.
- No ejecutar comandos destructivos.
- No usar sudo.
- No realizar conexiones SSH a producción.
- No mostrar valores de variables de entorno.
- No enviar correos, WhatsApp o notificaciones reales.

## Flujo obligatorio

1. Identificar el proyecto.
2. Crear una rama ai/<tipo>/<descripcion>.
3. Crear un worktree independiente.
4. Analizar el cambio solicitado.
5. Ejecutar el control de seguridad.
6. Ejecutar pruebas.
7. Generar un informe.
8. Crear un Pull Request.
9. Esperar aprobación humana.

## Entornos

ERP:
- Repositorio base: /opt/cmg-ai-factory/projects/erp
- Workspaces: /opt/cmg-ai-factory/workspaces/erp

Telemetría:
- Repositorio base: /opt/cmg-ai-factory/projects/telemetry
- Workspaces: /opt/cmg-ai-factory/workspaces/telemetry
