#!/usr/bin/env bash
# A throwaway PostgreSQL 16 only. Never consume a deployment URL or backup.
set -euo pipefail
cd "$(dirname "$0")/../../backend"
image=postgres:16@sha256:8c56a5f8982cf54400049fdfa1887ac6c3894f9a3c2e1c96646a69a7b9751084
legacy=0012_attachment_processing_audit
target=0017_attachment_snapshot
python="${PYTHON:-python}"
unset DOCKER_HOST DOCKER_CONTEXT DOCKER_TLS DOCKER_TLS_VERIFY DOCKER_CERT_PATH
local_docker() { docker --host=unix:///var/run/docker.sock "$@"; }
export POSTGRES_PASSWORD
POSTGRES_PASSWORD="$("$python" -c 'import secrets; print(secrets.token_hex(24))')"
cid="$(local_docker run --rm -d -e POSTGRES_PASSWORD -p 127.0.0.1::5432 "$image")"
trap 'local_docker stop -t 5 "$cid" >/dev/null' EXIT
pg() { local_docker exec -i "$cid" "$@"; }
port="$(local_docker port "$cid" 5432/tcp)"
[[ "$port" =~ ^127\.0\.0\.1:([0-9]+)$ ]] || exit 1
port="${BASH_REMATCH[1]}"
for _ in {1..60}; do
  if pg pg_isready -q -h 127.0.0.1 -U postgres; then break; fi
  sleep 1
done
pg pg_isready -h 127.0.0.1 -U postgres
pg createdb -U postgres candidate
pg createdb -U postgres recovery
migrate() {
  ODIRAG_DATABASE_URL="postgresql+asyncpg://postgres:$POSTGRES_PASSWORD@127.0.0.1:$port/$1" \
    ODIRAG_BOOTSTRAP_ADMIN=false "$python" -m alembic upgrade "$2"
}
query() { pg psql -X -qAt -v ON_ERROR_STOP=1 -U postgres -d "$@"; }
check_rows() {
  local result
  result="$(query "$1" <<'SQL'
SELECT version_num FROM alembic_version;
SELECT d.document_id, a.attachment_name, c.chunk_id, c.content
FROM chunks c JOIN attachments a ON a.id=c.attachment_id
JOIN documents d ON d.id=c.document_id AND d.id=a.document_id;
SELECT run_name FROM evaluation_runs;
SQL
)"
  [[ "$result" == "$2"$'\ndrill|fixture.pdf|page-1|synthetic\nold-run' ]] || {
    echo "Unexpected version or legacy rows in $1" >&2
    exit 1
  }
}
check_upgrade() {
  check_rows "$1" "$target"
  [[ "$(query "$1" <<'SQL'
SELECT count(*) FROM chunks WHERE attachment_snapshot IS NULL;
SELECT count(*) FROM evaluation_runs
WHERE protocol='legacy_oracle_filters' AND status='interrupted'
AND dispatch_after IS NULL AND dispatch_generation=0 AND execution_token IS NULL;
SQL
)" == $'1\n1' ]] || { echo "Unsafe legacy state in $1" >&2; exit 1; }
}

migrate candidate "$legacy"
query candidate <<'SQL'
INSERT INTO documents (document_id,title,source_url,content)
VALUES ('drill','Fixture','https://example.invalid/','synthetic');
INSERT INTO attachments (document_id,attachment_name,source_url)
SELECT id,'fixture.pdf','https://example.invalid/fixture.pdf' FROM documents;
INSERT INTO chunks (chunk_id, document_id, attachment_id, chunk_index, content, content_hash)
SELECT 'page-1',document_id,id,0,'synthetic',repeat('a',64) FROM attachments;
INSERT INTO evaluation_runs (run_name,started_at,finished_at) VALUES ('old-run',now(),NULL);
SQL
check_rows candidate "$legacy"
# Keep the archive in the temporary container. A restore must bring back the old schema.
pg pg_dump -U postgres -Fc -f /tmp/legacy.dump candidate
migrate candidate head
check_upgrade candidate
pg pg_restore --exit-on-error --single-transaction -U postgres -d recovery /tmp/legacy.dump
check_rows recovery "$legacy"
migrate recovery head
check_upgrade recovery
query recovery -c "SHOW server_version"
echo "PASS: $legacy -> $target, restore to $legacy in a separate database, re-upgrade"
