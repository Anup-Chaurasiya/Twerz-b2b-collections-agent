# Phase 15 release procedure

**Hold staging and pilot.** This is an operator procedure for a future authorised window. The local checks below do not authorise a rollout. Keep the landing project, DNS, credentials, cookies, analytics and lead data separate. app.twerz.com is a proposal only. Use [first-owner controls](FIRST-OWNER.md) and [incident and recovery controls](OPERATIONS.md). The Phase 15 image ends at 0015. The pilot measurement build used 0016. The current build requires [0021 private administration](../docs/redesign/signup/ADMIN.md) and [0023 direct Google configuration](../docs/redesign/signup/AUTH-SETUP.md) even before public sign-up is enabled. Revision 0024 adds synthetic pairing tables. Revision 0025 adds local mock snapshot pages. Revision 0026 adds reconciliation holds. Revision 0027 adds daily XML staging. Revision 0028 adds first-owner issuance and reviewed factor replacement. Apply 0029–0030 for case and assistant history. The matched API requires **0031** for daily rescan history and review fencing. Keep TWERZ_DAILY_XML off outside authorised rehearsals. Stop the previous API and worker before upgrading and preserve both recovery and Tally history. See the [local recovery procedure](../services/core/TALLY-LOCAL.md) and [daily Windows rehearsal](../services/core/TALLY-DAILY.md). Keep the connector disabled outside local fixtures. Verify the expected head against the approved migration image before starting services.

## Local checks

From the root with the locked core virtual environment, Docker Compose and the local PostgreSQL fixture running, use these PowerShell commands. The examples cannot start an authorised environment. They contain synthetic values and dummy image digests.

```powershell
$python = 'services/core/.venv/Scripts/python.exe'
& $python -B infra/check_release.py
& $python -B infra/check_release.py --spent-paise 560000
docker build -q -t twerz-core:readiness-0028 services/core
docker build -q -t twerz-web:readiness-0028 apps/web
& $python -B infra/rehearse.py
Push-Location services/core
.venv/Scripts/python.exe -m pytest -q tests/test_objects.py tests/test_results.py
.venv/Scripts/python.exe -m pytest -q tests/recovery_worker.py
Pop-Location
```

The spend example returns 1 at 80%. Run recovery in a separate pytest invocation so earlier export fixtures cannot block the downgrade. The Docker drill needs Compose with !reset support and a cached postgres:18.1-alpine image. It applies rehearsal.yaml over release.yaml with temporary staging-mode settings, internal networks, no published ports, disposable PostgreSQL and ephemeral TLS. It checks migration, a running worker, web, API, managed login configuration, anonymous denial and a reject-only scanner fixture. Separate tests simulate S3 with Moto. Real identity, malware scanning, storage policy and hosted recovery remain unverified.

Use a fresh disposable database for the revised, unreleased 0015 migration. An earlier local 0015 schema will not be upgraded automatically. Preserve any existing data and follow the rollback controls below before reapplying it.

Cleanup retries a failed object deletion after two minutes. Three failures leave the row in object_cleanup and count as a dead letter in worker health. Pause jobs, investigate storage and holds, reconcile the exact business, package and object, then authorise and audit resetting failures to zero and retry_at to null for that row only. Verify deletion and queue clearance after restart.

## Prepare each environment independently

1. Record Anup Chaurasiya's dated approval for the environment, image digests, configuration revision, resource budget, change window, stop conditions and rollback operator. Obtain separate authorisations for vendor contracts, spending, public ingress, DNS and data processing. Use a dedicated application project and private network per environment. Prefer an approved India region. No live action follows from reviewing this procedure.
2. Copy the matching [staging](staging.example) or [pilot](pilot.example) schema into a protected secret mount outside the checkout. Pilot maps to production. Supply all fields with single-line values. Keep a release digest record outside Git. Never print the rendered configuration. Limit Docker access to the operator because service environments contain secrets. Rotate separate random credentials per service and environment. Lock the registry to reviewed immutable images. Use the same web and core digests for promotion.
3. Prepare private PostgreSQL 18 with backups, point-in-time recovery, a root CA in TLS_DIR/db-ca.pem and a server certificate valid for the private alias db. Map PRIVATE_DB_IP to its private endpoint. Apply [the connection template](pg_hba.template) or equivalent provider policy with exact source addresses. Enforce default deny outside those hosts. Prepare the roles and permissions checked in services/core/src/twerz/setup_local.py using the database operator. Never run that local bootstrap on a hosted database. Use twerz for migrations only, twerz_schema as NOLOGIN owner, separate runtime, identity and worker logins without ownership, inheritance or BYPASSRLS. Check ownership transfers and RLS in staging before permitting traffic.
4. Prepare a distinct encrypted S3-compatible private bucket with public access and ACLs blocked, TLS only, a private route, path-style signing, conditional writes and AES256 encryption support. Substitute the exact BUCKET in [API](api.policy.json) and [worker](worker.policy.json) identity policy templates. Attach each only to its corresponding principal. Deny listing and administrative access. Use separate backup credentials. Restrict app egress to approved endpoints, including direct Google token exchange and signing keys for API only and separately approved authentication SMTP if enabled. Prove anonymous and wrong-environment requests fail. Verify that deleting an export actually purges eligible versions under the approved schedule. Never apply blanket expiry to held objects or originals.
5. Bind only private ingress on 443. Allow only the configured hostname at ingress, strip forwarded headers, deny direct container ports and disable URL logging. Mount TLS_DIR/chain.pem and key.pem readable by UID 65532. Configure the scanner image with a loopback-only ClamAV listener on 3310 and approved current definitions mounted from SCAN_DIR. Block uploads on unavailable or stale scanning. Confirm scanner startup, signature freshness, rejection and outage behavior before enabling access. The app rejects missing verdicts. Signature age requires operational monitoring.
6. Set ISSUER to `https://accounts.google.com` and register only `ORIGIN/api/v1/auth/google/callback` as CALLBACK on the matching Google web client. Keep PUBLIC_SIGNUP=false, EMAIL_ENABLED=false and transfer mode off for the default invite-only profile. Use authorization code, S256 PKCE, server-side token exchange, RS256, single audience, verified email and a Twerz passkey or authenticator for every managed user. Test session rotation, removal, CSRF and wrong-origin denial. Leave both tenant lists empty. RESULTS_TENANTS enables owner results and exports. REVIEW_TENANTS enables local suggestions and wording previews. Use comma-separated canonical business UUIDs after approval. Manual holds remain available. Apply flag changes with the worker stopped and recreate API, scanner and worker together. Recheck the session and direct routes after each change. Buyer contact, paid AI and hosted tracing remain disabled. Follow the [app domain and sign-in setup](../docs/redesign/signup/AUTH-SETUP.md#connecting-twerzcom-to-apptwerzcom) for approved authentication email and public registration.
7. Set an approved combined hosting and backup cap in integer paise. The example uses 700000 for the first cycle. Feed aggregate cycle spend from a trusted billing export into the checker with --spent-paise. The lower cap applies. Route JSON warnings at 80% and stops at 100% to Anup through the approved monitoring system. Treat missing or stale readings as a hold. Stop new spend at the cap. This is a local signal and exit code, not an automatic billing limit. Require a separate provider cap and evidence of alert delivery.

## Authorised window only

Use a clean shell on the approved host, from the application root. Validate the selected secret file on that host. Leave the other environment's secrets on its own host. Compare redacted identifiers across environments separately. The checker compares to the other example when only one file is supplied. Use the matching bound origin with no trailing slash. Run each command separately and stop on any failure. A first install skips the stop command if no services exist.

```sh
profile=staging
file=/run/twerz/$profile/release.env
python3 infra/check_release.py --"$profile" "$file"
dc() { docker compose --env-file "$file" -f infra/release.yaml --profile migration --profile jobs "$@"; }
dc config --quiet
dc pull
dc stop web worker scanner api
```

Keep ingress closed. Record prior digests and private configuration. Drain writes and workers. Verify a restorable database backup and matching object inventory with hashes. For an empty installation verify that both stores are empty. Confirm the expected database, migration role and cluster before continuing.

```sh
dc run --rm migrate
dc run --rm migrate alembic current --check-heads
dc up -d --wait api scanner web
dc ps
dc exec -T api python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/health/live').status)"
origin=$(sed -n 's/^ORIGIN=//p' "$file")
curl -fsS "$origin/api/health/ready"
curl -fsS "$origin/api/v1/session"
curl -sS -o /dev/null -w '%{http_code}' "$origin/api/v1/results"
```

Require **0031** from Alembic. Require 200, ready, a managed anonymous profile with local identity, public signup and transfer disabled, and 401 respectively. Check that email availability matches its approval. Verify TLS trust without bypasses. Test an invited fictional owner, two tenants with overlapping invoices, revoked access, replay, scanner and object failure, disabled feature denial and a reconciled import. Reconcile all pending work and prior submissions. Require zero unexpected recipients or providers. Then start jobs.

```sh
dc up -d --wait worker
dc exec -T worker python -m twerz.worker --health
dc ps
```

Observe queue lag below 60 seconds, no dead or expired jobs, Today mixed p95 at most 750 ms, denied access, stale imports, duplicate attempts, errors, storage drift and spend. Run the backup, incident and rollback drills on actual staging. Compare principal, proof and ZIP hashes, expiry and hold behavior, verify no cross-tenant access and record recovery time and backup age against four hours and 24 hours. Preserve a redacted evidence reference per check. Pilot requires separate written approval after these checks and the first-owner checklist. Repeat using profile=pilot on its own host. Never copy staging data or credentials.

## Stop and roll back

Close ingress and run `dc stop web worker scanner api`. A tenant pause alone does not stop exports. Preserve audit, outbox, job claims and evidence. Quarantine any later receipts and verify allocations before changing versions. Never overwrite a newer ledger.

- For a previous image compatible with the current schema set `file=/run/twerz/$profile/previous.env`, repeat validation and the startup checks with the approved prior digests. Leave writes closed until reconciliation succeeds.
- With writers stopped on an empty rehearsal database, use the 0031 migration image to run `dc run --rm migrate alembic downgrade 0030` and verify `dc run --rm migrate alembic current` before restoring matching 0030 builds. Daily device history blocks downgrade. Preserve the database and fix forward on populated systems. Revoke temporary operator grants, discard pending authentication attempts and invalidate sessions before any approved restore.

### Historical rollbacks for older images only

- Before reverting from 0016 to 0015, keep all services stopped and use the 0016 migration image. Only with an empty pilot_openings table run `dc run --rm migrate alembic downgrade 0015` and verify 0015 with `dc run --rm migrate alembic current`. If any enrolments exist, preserve them, stop the downgrade and correct forward. Do not run the 0016 upgrade job when restarting the previous 0015 build.
- Returning to 0014a requires the 0015 migration image. Check for pending object cleanup and any TW15 references. If neither exists run `dc run --rm migrate alembic downgrade 0014a` followed by `dc run --rm migrate alembic current`. Verify 0014a before switching to the prior release and its matching manifest. Never stamp past a refusal.
- With references, stay paused. Restore both backups into isolation, compare every scoped reference to its object hash, rehydrate bytes there as in tests/recovery_worker.py, reconcile later changes and obtain separate cutover approval. Prefer a compatible forward fix. A database dump alone cannot restore S3. An export history also blocks downgrade past 0013.
- Object writes precede database publication. A crash, denied publication or racing edit can leave an unreferenced object. Compare a privileged inventory against issue_proofs.content, case_packages.artifact and object_cleanup.ref while paused. Preserve originals, backups, holds and uncertain objects. Require human review and audit before any orphan deletion. Recheck current access, invalidate restored sessions and tickets and reconcile uncertain jobs before resuming. Follow [incident controls](OPERATIONS.md).
