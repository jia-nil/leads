# Shared helpers for the backup scripts (POSIX sh, runs on Alpine/busybox and Debian).
: "${BACKUP_DIR:=/backups}"
now_utc() { date -u +%Y-%m-%dT%H:%M:%SZ; }
clean() { printf '%s' "$1" | tr -d '"\\\n\r' | cut -c1-200; }              # safe to embed in the status JSON
latest_dump() { ls -1 "$BACKUP_DIR"/*.dump "$BACKUP_DIR"/*.dump.enc 2>/dev/null | sort | tail -n 1; }   # names sort by timestamp
decrypt_cat() {
  case "$1" in
    *.enc) [ -n "${BACKUP_PASSPHRASE:-}" ] || { echo "this backup is encrypted but BACKUP_PASSPHRASE is not set" >&2; return 1; }
           openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass env:BACKUP_PASSPHRASE -in "$1" ;;
    *) cat "$1" ;;
  esac
}
write_status() {  # write_status <file> <json>   (atomic, so readers never see half a file)
  printf '%s\n' "$2" > "$BACKUP_DIR/.$1.tmp" && mv "$BACKUP_DIR/.$1.tmp" "$BACKUP_DIR/$1"
}
