# Backup de la fábrica

La persistencia es híbrida (ADR 0012): PostgreSQL para los registros que lo
soportan y ficheros bajo `/opt/cmg-ai-factory/state` para el resto — incluidos
el cofre cifrado de credenciales, `command_runs`, `deliveries` y `pr_reviews`,
que **siempre** viven en ficheros. Un backup consistente captura ambos en la
misma pasada; de eso se encarga `scripts/backup.sh`, que produce dos artefactos
con la misma marca de tiempo en `/opt/cmg-ai-factory/backups`:

- `db-<fecha>.dump` — volcado de PostgreSQL en formato custom (`pg_restore`).
- `state-<fecha>.tar.gz` — todo `state/` menos `state/command-home` (cachés
  de uv/npm del Command Runner, reconstruibles).

Retención: 14 días (configurable con `AFA_BACKUP_RETENTION_DAYS`). El script
solo borra sus propios artefactos; los backups manuales no se tocan.

## Instalación (una vez, como root)

```bash
sudo cp infra/afa-backup.service /etc/systemd/system/afa-backup.service
sudo cp infra/afa-backup.timer /etc/systemd/system/afa-backup.timer
sudo systemctl daemon-reload
sudo systemctl enable --now afa-backup.timer
```

Comprobar: `systemctl list-timers afa-backup.timer` y, para una ejecución
inmediata, `sudo systemctl start afa-backup.service` seguido de
`journalctl -u afa-backup.service -n 20`.

## Restauración

```bash
# Base de datos (sobre una base vacía con el esquema que toque):
pg_restore --no-owner --dbname "$AFA_DATABASE_URL" backups/db-<fecha>.dump

# Estado en ficheros (con los servicios parados):
sudo systemctl stop afa-backend afa-frontend
tar -xzf backups/state-<fecha>.tar.gz -C /opt/cmg-ai-factory
sudo systemctl start afa-backend afa-frontend
```

Los dos artefactos deben restaurarse de la **misma** marca de tiempo: el estado
en ficheros y el de la base de datos se referencian entre sí (ejecuciones,
entregas, workspaces).
