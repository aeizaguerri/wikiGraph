#!/usr/bin/env bash
# Apply every migration to a throwaway PostgreSQL 16 container and print the
# resulting schema. Use it to check docs/database.md against the migrations.
#
#   scripts/dump_schema.sh > /tmp/schema.sql
#
# Needs Podman and the docker.io/library/postgres:16-alpine image.
set -euo pipefail

repo=$(cd "$(dirname "$0")/.." && pwd)
name="wikigraph-schema-$$"

podman run -d --rm --name "$name" -e POSTGRES_PASSWORD=unused -e POSTGRES_DB=wikigraph \
	docker.io/library/postgres:16-alpine >/dev/null
trap 'podman rm -f "$name" >/dev/null' EXIT
until podman exec "$name" psql -U postgres -d wikigraph -c 'select 1' >/dev/null 2>&1; do sleep 0.5; done

run_sql() { podman exec -i "$name" psql -X -q -v ON_ERROR_STOP=1 -U postgres -d wikigraph >/dev/null 2>&1; }

# The migrations grant to the roles Supabase provides.
run_sql <<'SQL'
CREATE ROLE anon NOLOGIN;
CREATE ROLE authenticated NOLOGIN;
CREATE ROLE service_role NOLOGIN BYPASSRLS;
SQL
for migration in "$repo"/supabase/migrations/*.sql; do
	run_sql < "$migration"
done

podman exec "$name" pg_dump -U postgres -d wikigraph --schema-only --no-owner --no-privileges
