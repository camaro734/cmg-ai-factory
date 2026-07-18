# Política de seguridad

Se consideran producción:

- Bases de datos reales.
- VPS de telemetría.
- Servidor Dell del ERP.
- Factusol/Delsol real.
- WhatsApp real.
- Servicios de correo reales.
- APIs que puedan crear, borrar o modificar información real.

Todo acceso a producción está denegado por defecto.

Los agentes solo pueden trabajar con:

- Repositorios clonados.
- Worktrees de ramas ai/*.
- Bases de datos de pruebas.
- Credenciales ficticias.
- Servicios simulados.
