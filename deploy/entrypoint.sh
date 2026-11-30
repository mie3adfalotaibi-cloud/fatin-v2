#!/bin/sh
# First start: seed an empty data volume with the knowledge base shipped in the image.
set -e
if [ "$1" = "serve" ] && [ ! -f "$FATIN_DATA_DIR/build/kb.jsonl" ]; then
  mkdir -p "$FATIN_DATA_DIR/build" "$FATIN_DATA_DIR/raw"
  cp -n /app/seed/build/* "$FATIN_DATA_DIR/build/"
  cp -n /app/seed/raw/* "$FATIN_DATA_DIR/raw/" 2>/dev/null || true
  echo "seeded $FATIN_DATA_DIR from the image"
fi
exec python -m fatin "$@"
