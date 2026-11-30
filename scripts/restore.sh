#!/usr/bin/env bash
# Restore a backup made by scripts/backup.sh. Stop Fatin first.
#   scripts/restore.sh data/backups/fatin-20261028-021500.sha256     (the set's checksum file)
# Encrypted sets (.gpg) need the private key in the operator's keyring.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then set -a; . ./.env; set +a; fi
SUM="${1:?usage: restore.sh <backup set .sha256 file>}"
DIR="$(cd "$(dirname "$SUM")" && pwd)"
STAMP="$(basename "$SUM" .sha256)"; STAMP="${STAMP#fatin-}"
DATA="${FATIN_DATA_DIR:-data}"
( cd "$DIR" && sha256sum --quiet -c "fatin-$STAMP.sha256" )
echo "checksums verified"

WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
plain() {   # path of the decrypted copy of a set member
  local f="$1"
  if [[ "$f" == *.gpg ]]; then gpg --batch --quiet --decrypt --output "$WORK/${f%.gpg}" "$DIR/$f"; echo "$WORK/${f%.gpg}"
  else echo "$DIR/$f"; fi
}
mapfile -t MEMBERS < <(awk '{print $2}' "$DIR/fatin-$STAMP.sha256")
for m in "${MEMBERS[@]}"; do
  case "$m" in
    fatin-build-*) KB="$(plain "$m")" ;;
    *) DBF="$(plain "$m")" ;;
  esac
done

case "$DBF" in
  *.pgdump)
    pg_restore --clean --if-exists --no-owner --single-transaction \
      --dbname="${FATIN_DATABASE_URL/postgresql+psycopg/postgresql}" "$DBF" ;;
  *.db)
    DB="$DATA/fatin.db"
    if [ -f "$DB" ]; then mv "$DB" "$DB.before-restore-$(date +%s)"; fi
    rm -f "$DB-wal" "$DB-shm"
    cp "$DBF" "$DB" ;;
  *) echo "unknown database backup: $DBF" >&2; exit 1 ;;
esac
tar -xzf "$KB" -C "$DATA"
python3 -m fatin migrate
echo "restored set $STAMP — start Fatin again (the semantic index rebuilds on its own)"
