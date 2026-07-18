#!/usr/bin/env bash

set -euo pipefail

PROJECT_PATH="${1:-}"
BRANCH_PREFIX="ai/"

if [ -z "$PROJECT_PATH" ]; then
    echo "ERROR: debes indicar la ruta del proyecto."
    echo "Uso: ./scripts/preflight.sh /ruta/al/worktree"
    exit 1
fi

if [ ! -d "$PROJECT_PATH/.git" ] && [ ! -f "$PROJECT_PATH/.git" ]; then
    echo "ERROR: la ruta no parece un repositorio o worktree Git."
    exit 1
fi

cd "$PROJECT_PATH"

CURRENT_USER="$(whoami)"
CURRENT_BRANCH="$(git branch --show-current)"

echo "Usuario: $CURRENT_USER"
echo "Proyecto: $PROJECT_PATH"
echo "Rama: $CURRENT_BRANCH"

if [ "$CURRENT_USER" = "root" ]; then
    echo "BLOQUEADO: no se permite trabajar como root."
    exit 1
fi

if [[ "$CURRENT_BRANCH" != "$BRANCH_PREFIX"* ]]; then
    echo "BLOQUEADO: debes trabajar en una rama ai/*."
    exit 1
fi

if git status --porcelain | grep -q .; then
    echo "AVISO: el worktree contiene cambios pendientes."
fi

DANGEROUS_PATTERNS=(
    "213.210.20.183"
    "api.sdelsol.com"
    "root@"
    "StrictHostKeyChecking=no"
    "rsync --delete"
)

FOUND=0

# Este script contiene los propios patrones, así que se detectaría a sí mismo y
# avisaría siempre. Se excluye solo él: el resto del repositorio sigue analizado.
#
# NO AMPLÍES ESTA EXCLUSIÓN. Cada fichero añadido aquí es un punto ciego, y una
# lista que crece acaba silenciando el detector entero. Si un fichero necesita
# contener estos patrones (por ejemplo unos tests), que los obtenga de este
# script en tiempo de ejecución en lugar de escribirlos literalmente.
SELF_EXCLUDE=":(exclude)scripts/preflight.sh"

for pattern in "${DANGEROUS_PATTERNS[@]}"; do
    if git grep -n -F "$pattern" -- "$SELF_EXCLUDE" >/dev/null 2>&1; then
        echo "AVISO: se ha detectado referencia peligrosa: $pattern"
        FOUND=1
    fi
done

echo
if [ "$FOUND" -eq 1 ]; then
    echo "PRECAUCIÓN: hay referencias que podrían apuntar a producción."
    echo "No ejecutes scripts ni servicios hasta revisarlas."
else
    echo "No se han encontrado los patrones básicos de producción."
fi

echo
echo "Preflight finalizado. Esto no sustituye una auditoría completa."
