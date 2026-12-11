#!/usr/bin/env bash
# Backend verification against a real PostgreSQL server.
#
#   ODIRAG_TEST_POSTGRES_URL=postgresql://USER:PASS@HOST:PORT/ADMIN_DB \
#     scripts/dev/pg_integration.sh [migrations|tests|all]
#
# The URL must allow CREATE DATABASE / DROP DATABASE: every step works in
# databases it creates and drops itself and never touches existing ones.
# Do not point it at a production server. Run from the repository root or
# from backend/. Start a disposable server with
#   docker compose -f deploy/local/compose.yml up -d postgres
set -euo pipefail

mode="${1:-all}"
: "${ODIRAG_TEST_POSTGRES_URL:?set ODIRAG_TEST_POSTGRES_URL to an admin URL of a disposable server}"
cd "$(dirname "$0")/../../backend"
python="${PYTHON:-python}"
admin="${ODIRAG_TEST_POSTGRES_URL/postgresql+asyncpg:/postgresql:}"

database() {  # database create|drop NAME  (on the admin server)
  "$python" - "$admin" "$2" "$1" <<'PY'
import sys

import psycopg
from psycopg import sql

admin, name, action = sys.argv[1:4]
statement = (
    "CREATE DATABASE {}" if action == "create" else "DROP DATABASE IF EXISTS {} WITH (FORCE)"
)
with psycopg.connect(admin, autocommit=True) as connection:
    connection.execute(sql.SQL(statement).format(sql.Identifier(name)))
PY
}

migrations() (  # subshell: its exports and EXIT trap stay inside
  local name="odirag_migration_$(date +%s)_$$"
  database create "$name"
  trap "database drop '$name' || true" EXIT
  local url="${admin%/*}/${name}"
  export ODIRAG_DATABASE_URL="${url/postgresql:/postgresql+asyncpg:}" ODIRAG_BOOTSTRAP_ADMIN=false
  "$python" -m alembic upgrade head
  "$python" -m alembic check
  "$python" -m alembic downgrade 0014_evaluation_reproducibility
  "$python" -m alembic upgrade head
  "$python" -m alembic downgrade 0002_observability_alerts
  "$python" -m alembic upgrade head
  "$python" -m alembic current | grep -q "(head)"
  # Never print the URL: it may carry a password.
  echo "migration round trip OK in temporary database ${name}"
)

tests() {
  ODIRAG_TEST_POSTGRES_URL="$admin" "$python" -m pytest -q -p no:cacheprovider tests/
}

case "$mode" in
  migrations) migrations ;;
  tests) tests ;;
  all) migrations; tests ;;
  *) echo "usage: $0 [migrations|tests|all]" >&2; exit 2 ;;
esac
