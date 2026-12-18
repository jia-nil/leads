#!/bin/sh
# Container entrypoint: one backup a day (after BACKUP_HOUR UTC) and one restore test a week (RESTORE_TEST_DAY, 0 = Sunday).
# `loop.sh --once` does a single pass and exits (used by tests).
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd); . "$SCRIPT_DIR/lib.sh"
: "${BACKUP_HOUR:=2}"; : "${RESTORE_TEST_DAY:=0}"
pass() {
  today=$(date -u +%Y%m%d); hour=$(date -u +%H | sed 's/^0//'); [ -n "$hour" ] || hour=0
  if [ "$hour" -ge "$BACKUP_HOUR" ] && ! ls "$BACKUP_DIR"/"${PGDATABASE}-${today}T"*.dump* >/dev/null 2>&1; then "$SCRIPT_DIR/backup.sh" || true; fi
  if [ "$(date -u +%w)" = "$RESTORE_TEST_DAY" ] && ls "$BACKUP_DIR"/"${PGDATABASE}-${today}T"*.dump* >/dev/null 2>&1 \
     && ! grep -q "\"at\":\"$(date -u +%Y-%m-%d)" "$BACKUP_DIR/status-restore.json" 2>/dev/null; then "$SCRIPT_DIR/restore-test.sh" || true; fi
}
[ "${1:-}" = "--once" ] && { pass; exit 0; }
echo "backup service started: daily after ${BACKUP_HOUR}:00 UTC, restore test on weekday ${RESTORE_TEST_DAY}"
while true; do pass; sleep 300; done
