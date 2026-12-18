#!/bin/sh
# One backup: dump -> (encrypt) -> read it back to prove it is valid -> manifest -> optional upload hook -> prune old ones.
# Needs PGHOST/PGUSER/PGPASSWORD/PGDATABASE. Optional: BACKUP_DIR, BACKUP_PASSPHRASE, BACKUP_KEEP_DAYS, BACKUP_UPLOAD_COMMAND.
set -u
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd); . "$SCRIPT_DIR/lib.sh"
: "${PGDATABASE:?PGDATABASE is required}"; : "${BACKUP_KEEP_DAYS:=14}"
mkdir -p "$BACKUP_DIR"
fail() { write_status status-backup.json "{\"ok\":false,\"at\":\"$(now_utc)\",\"error\":\"$(clean "$1")\"}"; echo "BACKUP FAILED: $1" >&2; rm -f "$BACKUP_DIR"/.*.part; exit 1; }

ts=$(date -u +%Y%m%dT%H%M%SZ); base="$PGDATABASE-$ts"; part="$BACKUP_DIR/.$base.part"
COUNTS="select tablename || '|' || (xpath('/row/c/text()', query_to_xml('select count(*) as c from public.' || quote_ident(tablename), false, true, '')))[1]::text from pg_tables where schemaname='public' order by tablename"
version=$(psql -Atc "select version_num from alembic_version" 2>/dev/null) || version=unknown
psql -Atc "$COUNTS" > "$BACKUP_DIR/.$base.manifest.part" || fail "could not read the database (check PGHOST/PGUSER/PGPASSWORD)"
pg_dump -Fc -Z 6 --no-owner --no-privileges > "$part" || fail "pg_dump failed"

final="$BACKUP_DIR/$base.dump"; encrypted=false
if [ -n "${BACKUP_PASSPHRASE:-}" ]; then
  openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass env:BACKUP_PASSPHRASE -in "$part" -out "$final.enc.part" || fail "encryption failed"
  rm -f "$part"; mv "$final.enc.part" "$final.enc"; final="$final.enc"; encrypted=true
else mv "$part" "$final"; fi

decrypt_cat "$final" | pg_restore --list > /dev/null 2>&1 || { rm -f "$final"; fail "the new backup could not be read back, so it was discarded"; }
{ echo "# alembic_version=$version"; cat "$BACKUP_DIR/.$base.manifest.part"; } > "$final.manifest"; rm -f "$BACKUP_DIR/.$base.manifest.part"

upload=none
if [ -n "${BACKUP_UPLOAD_COMMAND:-}" ]; then
  if BACKUP_FILE="$final" sh -c "$BACKUP_UPLOAD_COMMAND" >&2; then upload=ok; else upload=failed; echo "warning: upload command failed" >&2; fi
fi

# prune: delete backups older than BACKUP_KEEP_DAYS, but always keep the newest three
ls -1 "$BACKUP_DIR"/"$PGDATABASE"-*.dump "$BACKUP_DIR"/"$PGDATABASE"-*.dump.enc 2>/dev/null | sort | awk -v n=3 '{a[NR]=$0} END{for(i=1;i<=NR-n;i++)print a[i]}' | while read -r old; do
  [ -n "$(find "$old" -mtime +"$BACKUP_KEEP_DAYS" 2>/dev/null)" ] && rm -f "$old" "$old.manifest"
done

bytes=$(wc -c < "$final" | tr -d ' '); tables=$(grep -vc '^#' "$final.manifest")
write_status status-backup.json "{\"ok\":true,\"at\":\"$(now_utc)\",\"file\":\"$(basename "$final")\",\"bytes\":$bytes,\"encrypted\":$encrypted,\"tables\":$tables,\"alembic_version\":\"$(clean "$version")\",\"upload\":\"$upload\"}"
echo "backup ok: $(basename "$final") ($bytes bytes, $tables tables, upload: $upload)"
