#!/usr/bin/env bash
# Run from a reviewed checkout with ingress closed. Secrets never enter CI.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
exec 9>/run/lock/twerz-release.lock
flock -n 9
config=/etc/twerz/release.env
[[ $(stat -c '%a' "$config") == 600 ]]
case "$(uname -m)" in
  aarch64) arch=arm64 ;;
  x86_64) arch=amd64 ;;
  *) echo "Unsupported host architecture" >&2; exit 1 ;;
esac
for image in CORE_IMAGE SCAN_IMAGE; do
  grep -Eq "^${image}=[a-z0-9._:/-]+@sha256:[0-9a-f]{64}$" "$config"
done
dc() { docker compose -f compose.yaml --env-file "$config" --profile maintenance "$@"; }
dc config --quiet
dc pull
images=$(dc config --images)
while IFS= read -r ref; do
  [[ $(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$ref") == "linux/$arch" ]] ||
    { echo "Image incompatible with linux/$arch" >&2; exit 1; }
done <<< "$images"
export PGSERVICE=twerz_migrate PGSSLMODE=verify-full
[[ $(psql -XAtqc 'select current_database()') == twerz_production ]]
[[ $(psql -XAtqc 'select current_user') == twerz ]]
[[ $(psql -XAtqc 'select inet_server_addr() is not null') == t ]]
grep -Fxq "DB_HOST=$(psql -XAtqc '\echo :HOST')" "$config"
# Empty first installation requires explicit confirmation and empty storage.
if [[ ${1:-} == --first-install ]]; then
  [[ $(psql -XAtqc "select count(*) from pg_tables where schemaname='public'") == 0 ]]
  inventory=$(rclone lsf "${EVIDENCE_REMOTE:?}" --max-depth 1)
  [[ -z "$inventory" ]]
else
  dc stop scanner worker api
  bash backup.sh
fi
dc run --rm migrate
psql -X -v ON_ERROR_STOP=1 -f verify.sql
dc up -d --wait --force-recreate api scanner worker
curl -fsS --max-time 20 http://127.0.0.1:18000/health/ready
dc exec -T worker python -m twerz.worker --health
dc exec -T api python -c 'import socket
with socket.create_connection(("127.0.0.1",3310),timeout=5) as s:
 s.sendall(b"zPING\x00")
 if s.recv(5) != b"PONG\x00": raise SystemExit("Scanner unavailable")'
echo "Local probes passed. Keep ingress closed until acceptance checks pass."
