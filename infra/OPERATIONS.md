# Phase 14 operations

**Release blocked.** Use fictional businesses only. Review the local evidence in docs/STATUS.md before considering real records. The landing site, its credentials and analytics are outside this stack.

## Build and start order

1. From the root run `docker build -t twerz-core:rc services/core` and `docker build -t twerz-web:rc apps/web`. Record immutable image digests together. Core contains locked Python dependencies, Node and local OCR data. Web serves compiled assets on 8080 and proxies /api/ to private api:8000. Terminate TLS at a trusted ingress, strip forwarded headers there, deny direct upstream access and disable request logging. Mount ephemeral writable /tmp for OCR and Nginx. Run with a read-only root, dropped capabilities and no escalation.
2. Use separate databases, networks, keys and identity clients per environment. Set TWERZ_ENV and TWERZ_DB_NAME to matching values (staging with twerz_staging or production with twerz_production). Use TWERZ_DB_HOST=db on the private network. A managed database needs a verified encrypted connection or private TLS proxy before use. Keep integrations and hosted tracing off. Never copy local .env into images.
3. The database operator must prepare separate roles equivalent to the checks in services/core/src/twerz/setup_local.py. That bootstrap is local only. Verify no runtime role owns tables, bypasses RLS or inherits elevated privileges. Use separate random secrets, stored outside Git, for each role. Supply only TWERZ_DB_PASSWORD to the migration process. Pause workers and writes, verify a backup and run `alembic upgrade head` once then `alembic current --check-heads`. Expect 0014a. Allow time to backfill Today from committed openings and journal events. To roll back with writes paused, run `alembic downgrade 0014` and restore the previous API image. This removes derived rows and triggers only. Stop on a mismatched 0013 draft. Do not stamp over it.
4. Start the core image as API with TWERZ_RUNTIME_PASSWORD, TWERZ_IDENTITY_PASSWORD and managed OIDC settings TWERZ_ORIGIN, TWERZ_ISSUER, TWERZ_CLIENT_ID, TWERZ_CLIENT_SECRET and TWERZ_FACTOR_KEY per the [Google runbook](../docs/redesign/signup/AUTH-SETUP.md). Require HTTPS, local identity off, a verified callback, owner MFA and revocation tests. Check /health/live and /health/ready internally. Deployed readiness checks revision 0027. Start web after API. Only local/test registers simulated mail.
5. After reconciliation, start the same core digest with `python -m twerz.worker` and only TWERZ_WORKER_PASSWORD plus common environment settings. Run `python -m twerz.worker --health` regularly. Check process liveness independently. A tenant queue pause alone still permits export and expiry work.

## Monitoring and response

Aggregate numeric JSON events by event type. Use trace only to correlate a single request, never as a metric label. Track api.ms p95 for today=1, failed_access, status, today.stale on rebuilds, journal_ms, ranking_ms, queue.lag_seconds, dead_letters, suppression decisions and model.cost_microunits at the configured token rate. These are observations, not billing records. Protect logs, bound retention and do not enable verbose SQL, exception payloads, request URLs or hosted traces.

Block release above 750 ms mixed Today p95. Investigate lag over 60 seconds, expired leases, dead letters, access spikes, sudden suppression changes or unexpected spend. For a suspected leak revoke sessions, disable affected ingress and jobs, preserve scoped audit evidence and identify affected businesses. Notify the authorised incident owner through the approved process. For incorrect money stop posting, compare verified allocations and reversals with the books, then use linked corrections. Recheck access and replay IDs before redrive.

## Backup and recovery drill

From services/core use compatible pg_dump and pg_restore clients on PATH, a synthetic loopback database and its local administrative settings. Generate a separate Fernet key in an access-controlled location outside the checkout. Restrict both files to the operator. Never print the key. Example for a new key on a protected volume in PowerShell follows.

```powershell
uv run --locked python -c "from cryptography.fernet import Fernet; open('K:/protected/rc.key','xb').write(Fernet.generate_key())"
uv run --locked python -m twerz.backup backup D:/backups/rc.dump K:/protected/rc.key
uv run --locked python -m twerz.backup restore D:/backups/rc.dump K:/protected/rc.key
uv run --locked pytest -q tests/recovery_worker.py --tb=short
```

The utility buffers a local logical dump in memory. Use only trusted archives. Authentication precedes destination creation. Restore creates a random database with connections disabled, revokes application access and then imports in one transaction. On failure retain the quarantined destination for review. The source stays intact. The script never grants worker access.

Compare tenant memberships, document SHA-256 values, approved receipt allocations net of reversals, queue state and audit/outbox entries. Check changes after the backup separately. Invalidate restored sessions, tickets and stale approvals before any cutover. Match each submitted or uncertain message to external acceptance evidence by submission ID. Keep all application roles disconnected if any outcome is unknown. Never retry blindly. Only after signed reconciliation may a database operator grant scoped CONNECT and restart services. Prove one synthetic replay has no duplicate effect. Record elapsed recovery time and backup age. The trial objectives are four hours to recover and at most 24 hours of data loss. Local tests cannot prove managed recovery.

## Retention and rollback

The privileged database operator records authorisation and locks the exact business and completed package before changing legal_hold. Bind both UUIDs and expected prior state. Require exactly one affected row and confirm export_held or export_released in audit_events before commit.

```sql
UPDATE case_packages SET legal_hold = :new_hold
WHERE bid = :business AND id = :package AND state = 'ready'
  AND legal_hold = :expected AND legal_hold <> :new_hold
RETURNING id;
```

A hold preserves a generated copy without extending its download window. After release the worker clears expired copies on its next sweep. Preserve underlying financial and audit events. Apply approved retention to restored copies before opening access. Original records, downloaded files and managed backups require separate policies.

For rollback freeze writes and stop all workers. Compare release digests, migration head and latest cash events. Rehearse the prior compatible application against a copy first. Prefer rolling back application images while keeping compatible schema. Downgrade to 0013 only on a verified copy with no held packages. The migration rejects active holds. Never release a hold to make rollback possible. If incompatible, keep access closed and roll forward. Recheck isolation, health, totals and submission state before reopening.
