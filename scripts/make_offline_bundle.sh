#!/usr/bin/env bash
# Run on a machine with internet, same OS and Python (3.13, Linux x86_64) as the target server.
# Produces vendor/ with every wheel, each checked against the hashes in requirements.lock.
# On the offline server:  pip install --require-hashes --no-deps --no-index --find-links vendor -r requirements.lock
# Refresh the lock after changing requirements.txt:
#   uv pip compile --generate-hashes --python-version 3.13 --universal requirements.txt -o requirements.lock
#   cyclonedx-py requirements requirements.lock --of JSON -o sbom.cdx.json      # software bill of materials
set -euo pipefail
cd "$(dirname "$0")/.."
pip download --require-hashes --no-deps --only-binary=:all: --python-version 3.13 --platform manylinux2014_x86_64 \
    --platform manylinux_2_28_x86_64 --platform manylinux_2_17_x86_64 -r requirements.lock -d vendor
echo "wheels in vendor/ — copy them with the project, plus the Ollama installer and ~/.ollama/models"
