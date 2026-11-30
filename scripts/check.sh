#!/usr/bin/env bash
# Quality gate before every release: tests (SQLite, and PostgreSQL when FATIN_TEST_PG_URL is set),
# coverage, static security scan, known-vulnerability audit of dependencies, and the evaluation set.
set -euo pipefail
cd "$(dirname "$0")/.."
echo "== tests + coverage"
python3 -m coverage run --source=fatin -m pytest -q tests
python3 -m coverage report --fail-under=80 --skip-covered
echo "== bandit"
python3 -m bandit -q -r fatin kb -ll
echo "== pip-audit"
python3 -m pip_audit -r requirements.lock --require-hashes --progress-spinner off
echo "== evaluation (retrieval and decisions, no model)"
FATIN_USE_LLM=0 python3 -m fatin eval
