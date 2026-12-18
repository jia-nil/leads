#!/bin/sh
# Restore a backup:  restore.sh <backup file> [target database]
# The default target is a NEW database (<name>_restored), so nothing is overwritten. To replace the live database,
# stop the api and worker first and run with RESTORE_CONFIRM=yes and the live database name as the target.
set -eu
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd); . "$SCRIPT_DIR/lib.sh"
file=${1:?usage: restore.sh <backup file> [target database]}; : "${PGDATABASE:?PGDATABASE is required}"
target=${2:-${PGDATABASE}_restored}
[ -f "$file" ] || { echo "no such file: $file" >&2; exit 1; }
if [ "$target" = "$PGDATABASE" ]; then
  [ "${RESTORE_CONFIRM:-}" = "yes" ] || { echo "Refusing to overwrite the live database '$PGDATABASE'. Stop the api and worker, then re-run with RESTORE_CONFIRM=yes." >&2; exit 2; }
  flags="--clean --if-exists"
else
  psql -d postgres -Atc "select 1 from pg_database where datname='$target'" | grep -q 1 || psql -d postgres -qc "create database \"$target\""
  flags=""
fi
decrypt_cat "$file" | pg_restore --no-owner --no-privileges $flags -d "$target"
echo "restored $(basename "$file") into database '$target'"
