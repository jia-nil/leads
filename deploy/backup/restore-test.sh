#!/bin/sh
# Proves the newest backup can really be restored: restores it into a scratch database, then checks the schema version and row counts against the manifest taken when the backup was made.
set -u
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd); . "$SCRIPT_DIR/lib.sh"
: "${PGDATABASE:?PGDATABASE is required}"
fail() { write_status status-restore.json "{\"ok\":false,\"at\":\"$(now_utc)\",\"file\":\"$(clean "${dump##*/}")\",\"error\":\"$(clean "$1")\"}"; echo "RESTORE TEST FAILED: $1" >&2; exit 1; }
dump=$(latest_dump); [ -n "$dump" ] || { dump=""; fail "there is no backup to test"; }
scratch="restore_check_$(date -u +%Y%m%d%H%M%S)"
trap 'psql -d postgres -qc "drop database if exists \"$scratch\"" >/dev/null 2>&1' EXIT
psql -d postgres -qc "create database \"$scratch\"" || fail "could not create a scratch database (the database user needs CREATEDB)"
decrypt_cat "$dump" | pg_restore --no-owner --no-privileges -d "$scratch" 2> "$BACKUP_DIR/.restore.err" || fail "pg_restore failed: $(head -c 150 "$BACKUP_DIR/.restore.err" | tr '\n' ' ')"
rm -f "$BACKUP_DIR/.restore.err"
[ -f "$dump.manifest" ] || fail "the backup has no manifest to compare with"

want=$(sed -n 's/^# alembic_version=//p' "$dump.manifest"); got=$(psql -d "$scratch" -Atc "select version_num from alembic_version" 2>/dev/null) || got=none
[ "$want" = "unknown" ] || [ "$want" = "$got" ] || fail "schema version mismatch after restore (backup $want, restored $got)"

checked=0; bad=""
while IFS='|' read -r table expected; do
  case "$table" in '#'*|'') continue ;; esac
  actual=$(psql -d "$scratch" -Atc "select count(*) from public.\"$table\"" 2>/dev/null) || { bad="$bad $table(missing)"; continue; }
  tol=$((expected / 100)); [ "$tol" -lt 5 ] && tol=5          # writes can land while the dump runs
  diff=$((actual - expected)); [ "$diff" -lt 0 ] && diff=$((-diff))
  [ "$diff" -le "$tol" ] || bad="$bad $table(backup=$expected,restored=$actual)"
  checked=$((checked + 1))
done < "$dump.manifest"
[ -z "$bad" ] || fail "restored data does not match the backup:$bad"
[ "$checked" -gt 0 ] || fail "nothing was checked"
write_status status-restore.json "{\"ok\":true,\"at\":\"$(now_utc)\",\"file\":\"${dump##*/}\",\"tables_checked\":$checked,\"alembic_version\":\"$(clean "$got")\"}"
echo "restore test ok: ${dump##*/} restored and verified ($checked tables)"
