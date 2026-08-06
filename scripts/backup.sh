#!/usr/bin/env bash
# Backup consistente de la fábrica: PostgreSQL + state/ en la misma pasada.
#
# La persistencia es híbrida (ADR 0012): parte del estado vive en PostgreSQL
# (AFA_DATABASE_URL) y parte en ficheros bajo /opt/cmg-ai-factory/state
# (command_runs, deliveries, pr_reviews, el cofre cifrado de credenciales...).
# Un backup útil tiene que capturar AMBOS a la vez; este script produce los dos
# artefactos con la misma marca de tiempo y aplica retención.
#
# Se ejecuta como `aifactory` desde la unidad `afa-backup.timer` (ver
# infra/BACKUP_SETUP.md), con infra/.env cargado para AFA_DATABASE_URL.
# También puede lanzarse a mano: scripts/backup.sh
#
# Se excluye state/command-home: son cachés de uv/npm del Command Runner
# (cientos de MB reconstruibles). Todo lo demás entra, incluido el cofre de
# credenciales (que ya está cifrado en reposo) y las sesiones de las
# herramientas de entrega.

set -euo pipefail

BACKUP_DIR="${AFA_BACKUP_DIR:-/opt/cmg-ai-factory/backups}"
STATE_PARENT="/opt/cmg-ai-factory"
RETENTION_DAYS="${AFA_BACKUP_RETENTION_DAYS:-14}"

if [ "$(whoami)" = "root" ]; then
    echo "BLOQUEADO: el backup se ejecuta como aifactory, no como root."
    exit 1
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

echo "Backup ${STAMP} en ${BACKUP_DIR}"

# --- PostgreSQL --------------------------------------------------------------
# Formato custom: comprimido y restaurable con pg_restore (también parcialmente).
# Sin AFA_DATABASE_URL no hay base de datos que volcar (persistencia JSON pura).
if [ -n "${AFA_DATABASE_URL:-}" ]; then
    DB_FILE="$BACKUP_DIR/db-$STAMP.dump"
    pg_dump --format=custom --no-owner --file="$DB_FILE" "$AFA_DATABASE_URL"
    chmod 600 "$DB_FILE"
    echo "  PostgreSQL: $(du -h "$DB_FILE" | cut -f1) en $(basename "$DB_FILE")"
else
    echo "  PostgreSQL: AFA_DATABASE_URL no declarada, se omite (persistencia JSON)."
fi

# --- state/ ------------------------------------------------------------------
STATE_FILE="$BACKUP_DIR/state-$STAMP.tar.gz"
tar -czf "$STATE_FILE" \
    --exclude="state/command-home" \
    -C "$STATE_PARENT" state
chmod 600 "$STATE_FILE"
echo "  state/: $(du -h "$STATE_FILE" | cut -f1) en $(basename "$STATE_FILE")"

# --- Retención ---------------------------------------------------------------
# Solo borra lo que este script produce (db-*.dump, state-*.tar.gz): cualquier
# otro fichero del directorio (backups manuales pre-migración...) no se toca.
BORRADOS="$(find "$BACKUP_DIR" -maxdepth 1 -type f \
    \( -name 'db-*.dump' -o -name 'state-*.tar.gz' \) \
    -mtime +"$RETENTION_DAYS" -print -delete | wc -l)"
echo "  Retención: ${RETENTION_DAYS} días; ${BORRADOS} ficheros antiguos borrados."

echo "Backup ${STAMP} completado."
