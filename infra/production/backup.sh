#!/usr/bin/env bash
# Dedicated read-only service credentials via pg_service.conf, pgpass and rclone.
set -euo pipefail
umask 077
: "${AGE_RECIPIENT:?}" "${BACKUP_REMOTE:?}" "${EVIDENCE_REMOTE:?}"
[[ "$BACKUP_REMOTE" != "$EVIDENCE_REMOTE" ]]
export PGSERVICE=twerz_backup PGSSLMODE=verify-full
[[ $(psql -XAtqc 'select current_database()') == twerz_production ]]
stamp=$(date -u +%Y%m%dT%H%M%SZ)
work=$(mktemp -d)
trap 'rm -f "$work/ledger.age" "$work/files.age"; rmdir "$work"' EXIT
# Permission gaps (including RLS) must fail the dump, never silently omit rows.
pg_dump --format=custom --no-password | age -r "$AGE_RECIPIENT" > "$work/ledger.age"
rclone lsjson "$EVIDENCE_REMOTE" --recursive --files-only --hash |
  age -r "$AGE_RECIPIENT" > "$work/files.age"
# The destination is a separately credentialed encrypted rclone crypt remote.
rclone copy "$EVIDENCE_REMOTE" "$BACKUP_REMOTE/objects" --immutable --quiet
rclone copy "$work" "$BACKUP_REMOTE/snapshots/$stamp" --immutable --quiet
rclone check "$work" "$BACKUP_REMOTE/snapshots/$stamp" --download --quiet
printf 'Backup completed %s\n' "$stamp"
