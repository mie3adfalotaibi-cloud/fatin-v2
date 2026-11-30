#!/usr/bin/env bash
# Back up Fatin's database (PostgreSQL or SQLite) and its built knowledge base.
#   scripts/backup.sh [target-dir]        default: data/backups ; keeps the last FATIN_BACKUP_KEEP (14)
# Optional encryption at rest: FATIN_BACKUP_GPG_RECIPIENT=<key id or e-mail of a public key in the keyring>
# Schedule daily, e.g. cron:  15 2 * * *  /opt/fatin/scripts/backup.sh /backup/fatin
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then set -a; . ./.env; set +a; fi
DEST="${1:-data/backups}"
KEEP="${FATIN_BACKUP_KEEP:-14}"
DATA="${FATIN_DATA_DIR:-data}"
STAMP="$(date +%Y%m%d-%H%M%S)"
URL="${FATIN_DATABASE_URL:-}"
mkdir -p "$DEST"
chmod 700 "$DEST"
umask 077

if [[ "$URL" == postgresql* ]]; then
  DB_FILE="fatin-$STAMP.pgdump"
  pg_dump --format=custom --no-owner --dbname="${URL/postgresql+psycopg/postgresql}" --file="$DEST/$DB_FILE"
else
  DB_FILE="fatin-$STAMP.db"
  # online, consistent copy even while Fatin is running (WAL mode)
  python3 - "$DATA/fatin.db" "$DEST/$DB_FILE" <<'PY'
import sqlite3, sys
src, dst = sqlite3.connect(sys.argv[1]), sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
dst.close(); src.close()
PY
fi
KB_FILE="fatin-build-$STAMP.tar.gz"
tar --exclude='vectors-*' -czf "$DEST/$KB_FILE" -C "$DATA" build

FILES=("$DB_FILE" "$KB_FILE")
if [ -n "${FATIN_BACKUP_GPG_RECIPIENT:-}" ]; then
  for f in "${FILES[@]}"; do
    gpg --batch --yes --trust-model always --encrypt --recipient "$FATIN_BACKUP_GPG_RECIPIENT" \
        --output "$DEST/$f.gpg" "$DEST/$f"
    rm -f "$DEST/$f"
  done
  FILES=("$DB_FILE.gpg" "$KB_FILE.gpg")
fi
# checksums use bare file names, so they verify from inside the backup folder wherever it is copied
( cd "$DEST" && sha256sum "${FILES[@]}" > "fatin-$STAMP.sha256" )

# keep the newest $KEEP sets
mapfile -t OLD < <(ls -1t "$DEST"/fatin-*.sha256 2>/dev/null | tail -n +$((KEEP + 1)))
for f in "${OLD[@]}"; do
  s="$(basename "$f" .sha256)"; s="${s#fatin-}"
  rm -f "$DEST/fatin-$s".* "$DEST/fatin-build-$s".*
done
echo "backup: $DEST/${FILES[0]} (+ ${FILES[1]}, fatin-$STAMP.sha256)"
