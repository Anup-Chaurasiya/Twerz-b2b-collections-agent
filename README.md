# Twerz local stack

Use the application root. The earlier `frontend/` and `backend/` starters are independent.
Install Docker with Compose v2 or newer (Linux containers), uv 0.13.17 and Node 26.13.0 LTS with npm 11.20.0. uv can download Python 3.12.16. The first run needs registry access.

## Windows PowerShell

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
docker compose --env-file .env -f infra/compose.yaml up -d --wait db
docker compose --env-file .env -f infra/compose.yaml run --build --rm migrate
uv run --no-project --python 3.12.16 scripts/verify.py
```

Sign-in is disabled by default. For a **synthetic local database only**, run the following in the API terminal before starting Uvicorn. Skip the invitation command if the test owner already has a business.

```powershell
$env:TWERZ_LOCAL_IDENTITY = "true"
uv run --directory services/core --locked python -m twerz.first_owner
```

Enter `owner@example.test` at the hidden prompt. Keep the code private. Start the API in that same terminal, then the worker and web app in separate terminals at the root.

```powershell
uv run --directory services/core --locked uvicorn twerz.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
uv run --directory services/core --locked python -m twerz.worker
npm.cmd --prefix apps/web run dev
```

Open [local sample sign-in](http://localhost:5173/?local=1), select `owner@example.test` and click **Continue**. For first use, paste the code, check **I’m setting up a new business**, enter a synthetic name and language, then accept. The plain root URL hides sample accounts. If sign-in is still disabled, restart the API with the flag set and reopen the sample link. See [local access](docs/ACCESS.md) for logout and disabling test accounts.

## Linux

```sh
test -e .env || cp .env.example .env
docker compose --env-file .env -f infra/compose.yaml up -d --wait db
docker compose --env-file .env -f infra/compose.yaml run --build --rm migrate
uv run --no-project --python 3.12.16 scripts/verify.py
```

Use separate terminals at the root.

```sh
uv run --directory services/core --locked uvicorn twerz.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
uv run --directory services/core --locked python -m twerz.worker
npm --prefix apps/web run dev
```

## Inspect Results and private case exports

Use a synthetic business and the local API, worker and web commands above. Stop writers and drain workers before upgrading an existing test database. After a backup, run `uv run --directory services/core --locked alembic upgrade 0013` from the application root. This includes the preceding scan and mail migrations. No new settings or services are required.

1. Sign in as owner. Open **Today → Results** or [Results](http://localhost:5173/results). Import a complete snapshot per company. Resolve differences and use books dated today or yesterday in India. A missing or stale invoice hides the combined totals. The report uses the current server cutoff.
2. Expand **Review opening balances**. Verify all overdue invoices before confirming once. This fixes the group, age, buyer, dispute state and principal. Later imports cannot expand the group. Recovery counts approved principal by value date during the first 30 India dates starting with confirmation, capped per bill and net of linked reversals. Earlier allocations are already in the opening balance.
3. Check **This week** for Monday through today. The app generates this summary on read. Reversals count on their reversal date and can make a week negative. Follow an invoice to check allocations, promises and issue history. The missed figure records shortfall at the due date, even after a late payment. Current shortfalls and holds may overlap. The issue median runs from opening to release. Imported credits cover bank files only. Unresolved credits also include unmatched manual credits and unapplied receipt amounts.
4. Expand an invoice and select **Export case**. The background worker builds the archive from the request cutoff. Queued snapshots and ready archives expire seven days from request. The worker retries failed builds after one minute and discards the snapshot after three failures. The original owner can click **Download ZIP** before expiry. Each click requests a single-use two-minute ticket. Extract the ZIP, open `index.html` and compare each file with the SHA-256 digest in `manifest.json`. The manifest checks integrity only. It does not certify authenticity or legal completeness.
5. Review the missing items and the document contents. Proof labels come from the linked issue. The app preserves original available PNGs. Imported CSVs are represented by invoice records. Export again after a correction or new proof. A previous copy stays unchanged. Download access ends at expiry even if the worker is offline. Restart the worker to clear expired stored copies. Local downloads remain under the recipient’s control.

For rollback, stop the API and worker and run `uv run --directory services/core --locked alembic downgrade 0012` only on an empty Results store. The migration refuses to discard confirmed openings or export history. Use a forward fix on populated databases.

## Try the local email simulator

Use the local setup above with synthetic records. Migration `0012` follows `0011`. To upgrade an existing local test stack, review the migration and back up the database first. From `services/core` run `uv run --locked alembic upgrade 0012`. Stop the app before rollback. `uv run --locked alembic downgrade 0011` refuses to discard mail history. Restore a pre-upgrade test backup separately if the journal has entries.

1. Sign in as owner. Open a fresh outstanding invoice with no holds, active promises or snooze. Expand **Simulated email · owner review**. Enable simulated email for the business. The suggested window is weekdays 09:00–18:00 IST with one submission per buyer in 24 hours. **Disable business email** stops the channel.
2. Grant balance permission to a unique fictional address such as `accounts@example.test`. A proof also needs document permission and a checked, released issue. The simulator records the immutable proof and review IDs. Private bytes stay in proof storage.
3. Choose English, Hindi or Hinglish. Try “Hello team, thank you for your time.” The editable courtesy line accepts up to 180 characters from a limited vocabulary. Review the exact server-rendered email. Approval expires 24 hours after preview. Cancel a queued approval before editing it. A new preview invalidates the old approval.
4. Choose **Approve and queue**, then **Dispatch or reconcile**. Inspect **Thread and local inbox**. If only quiet hours block submission, the open invoice retries at the next window or expiry. Reopen the email panel to resume after leaving. Dispatch requires the approving owner’s live session. The internal task worker never sends email.
5. Use **Log activity** for an internal note or simulated reply. Linked replies enter the existing reply review flow. Verify a claim against bank evidence separately. Use a fresh synthetic buyer to try the permanent opt-out.

The local and test callback route `POST /api/v1/mail/webhook` additionally requires an owner session, CSRF and an optional process environment secret `TWERZ_FAKE_MAIL_SECRET` of at least 32 characters. Leave it unset to disable callbacks. The simulator supplies `X-Mail-Time` (Unix seconds, within five minutes) and `X-Mail-Signature` (hex HMAC-SHA256 over the selected business UUID, a dot, timestamp, a dot and unmodified request bytes). Use a unique event UUID. See `services/core/tests/test_mail.py` for synthetic examples. No network delivery adapter is installed.

## Try invoice imports

Use a fresh synthetic business and the [local sign-in guide](docs/ACCESS.md). Invite `accounts@example.test` as an operator. After accepting, open [Invoice imports](http://localhost:5173/imports). Viewers can read confirmed imports and invoices.

Choose a UTF-8 CSV up to 1 MiB, with a header, 1–1,000 data rows and at most 32 columns. Use one source company and books date. Map each field once and check the preview. Dates use YYYY-MM-DD and INR amounts accept up to two decimal places. Example synthetic input for a local `invoices.csv` follows.

```csv
source_company,buyer_ref,invoice_ref,issued_on,due_on,original_inr,open_inr,as_of
DEMO,A,DEMO-240,2026-11-02,2026-12-02,240000.00,240000.00,2026-12-14
DEMO,B,DEMO-080,2026-11-05,2026-12-05,80000.00,80000.00,2026-12-14
DEMO,C,DEMO-030,2026-11-07,2026-12-07,30000.00,30000.00,2026-12-14
```

Confirm ₹3,50,000. Expand a bill and open its invoice. Repeat the file to reuse the last confirmed mapping for those headings in this business. The file total counts identical bills once. The tracked total keeps existing balances, even when a row changes or disappears. A later file can add valid new bills alongside those differences. Correct invalid rows and conflicting duplicates before confirmation.

On invoice detail, review the latest difference against the source. Only the owner can correct an opening from the same books date. This appends a linked version. A later balance change stays a reconciliation difference. Imports never post cash. If the books change during preview, return to mapping and preview again.

Migration `0005` needs no new settings. It retains the file hash, mapping, validated source facts and audit history in PostgreSQL. Raw uploads stay in memory. On a disposable database with no import history, run `uv run --directory services/core --locked alembic downgrade 0004` to roll back this phase. The downgrade refuses to discard previews or imported buyers. Keep a matching backup for populated databases.

For a separate browser check after building the web app, with local Chrome installed and port 18765 free, run

```sh
uv run --directory services/core --locked --with playwright==1.56.0 pytest -q tests/browser_imports.py --tb=short
```

## Try Today

After signing in to a synthetic business, open [Today](http://localhost:5173/today). For the routine review path, set every `as_of` in the sample CSV to today in India before importing. An older export demonstrates the refresh prompt. Only matching confirmed figures from today or yesterday are current. A missing bill or changed amount needs review and does not count as cash.

Open an invoice or choose **Buyer history** for the breakdown. **Manage task** lets owners and operators assign an active teammate, add an internal call note or snooze routine review for the whole buyer until midnight in India. Review issues remain visible. Viewers have read access. The language button switches central actions between English and Hindi. No action contacts a buyer.

Migration `0006` adds private buyer activity and an audit trigger. No new settings or services are required. Run `uv run --directory services/core --locked alembic upgrade head`. On an empty activity store, roll back with `uv run --directory services/core --locked alembic downgrade 0005`. The migration refuses to discard populated activity. Keep a matching backup for a populated restore.

The browser check above signs in an operator and owner in a disposable database and saves synthetic screenshots in `private/phase06/`. The browser harness controls the India business date and leaves authentication expiry on real time.

## Review promises and cash

Open an invoice from Today, Buyer history or Imports. In Collections, record the exact promise date, amount and source, or log a claim. A claim holds the buyer’s invoices until an owner explicitly resolves or rejects it. Use Uncertain match for an invoice-specific question. For an unknown payer, open Today → Unmatched bank credits. Save the account, transaction ID, amount, date and source without choosing an invoice. Once identified, verify the matching details on the correct invoice to remove the credit from the queue. Record an evidence reference only. Keep bank documents outside this demo.

An operator can prepare a receipt. The owner can load it under Verify bank receipt, check the account, stable transaction ID, date and allocations, and link the relevant claim. Enter the bank time in IST for a same-day promise. Only proven payments after the promise count toward it. Review the balance change before approving. Unallocated money stays separate. Use Post adjustment for deductions and Reverse receipt with a reason for corrections. Unrelated activity preserves prepared receipts. Refresh if a change occurs during confirmation. A change to a split invoice or the same bank identity can expire the draft. Reversing a linked receipt reopens a resolved claim for review.

If bank time arrives later, an owner can use Confirm bank time on the invoice where the receipt was posted. Choose the receipt, enter the verified IST time and evidence, then confirm. This updates promise attribution without posting cash again. Eligible credits count in value-date order.

Migration `0007` adds an append-only collection journal under tenant policies. Migration `0007b` adds the tenant-scoped unmatched credit queue. Downgrading to `0007` is blocked once unmatched credits or timestamp corrections exist. The update needs no new credentials, dependencies or configuration. Run `uv run --directory services/core --locked alembic upgrade head`. On a disposable database with an empty journal, use `uv run --directory services/core --locked alembic downgrade 0006`. A populated journal blocks downgrade. Retain a matching database and application backup.

Run `npm.cmd --prefix apps/web run build` and `uv run --directory services/core --locked --with playwright==1.56.0 pytest -qs tests/browser_imports.py --tb=short` with local PostgreSQL and Chrome. The disposable browser run saves A and B under `private/phase07/` before the reversal and late payment.

## Reconcile a synthetic bank file

Use a fresh local business with the synthetic invoice snapshot. Open Today → Reconcile bank file or [Bank](http://localhost:5173/bank). Upload the synthetic `Twerz-Start/fixtures/bank.csv`. The optional kit is local. The same inputs appear in `services/core/tests/test_imports.py` and `test_bank.py`.

Use one account per UTF-8 CSV, up to 1 MiB and 1,000 credit rows. Required headings are `account_ref,external_txn_id,value_date,amount_inr,narration`. Optional headings are `booked_date,reference,invoice_ref,buyer_ref`. Dates use YYYY-MM-DD. Booking defaults to the value date. Amounts must be positive INR with at most two decimal places. Use the bank's stable identifiers consistently, including case. Correct missing IDs, invalid rows and conflicting evidence before confirming. Exact repeats count once.

1. Select the company for a new account. An operator can preview and give the owner the private preview link. The owner confirms the permanent link on first import. For later imports choose the saved link. Changed books require another preview.
2. Check each source row. Strong suggestions require an invoice plus buyer or claim reference evidence, compatible dates and sufficient balance. Competing evidence goes to review. An amount within 1% of the open balance alone can pause reminders but cannot select a bill. The owner can dismiss an unrelated transfer with a reason while keeping it unmatched.
3. Verify the source and select a bill. Edit splits within the same company and buyer, link a claim if applicable, then review and approve. Resolve claims separately. Use the approved invoice link for a reasoned reversal or a separate owner-approved fee or TDS adjustment. Only approved cash allocations count toward receipts.
4. Choose an as-of date in India. Imported gross equals allocated plus unallocated plus reversed. Unallocated includes partial excess. Manual receipts join these totals once the same bank identity is imported. Open principal and deductions cover all invoices in the business. Receipts use value dates, including later approvals. Adjustments and reversals use the India business date of the event.

The existing API and PostgreSQL configuration serve the bank workflow. From `services/core`, run `uv run --locked alembic upgrade head` and `uv run --locked alembic current --check-heads`. Migration `0009` stores immutable source rows and previews under tenant policies. Only owners and operators can open sources. Keep request bodies and bank narration out of logs. Before any bank previews exist, roll back with `uv run --locked alembic downgrade 0008a`. Populated bank history blocks this downgrade. Preserve backups and use a forward correction.

## Inspect internal work

For an existing local PostgreSQL 18 stack, stop API writers and workers and allow leases to drain before upgrading. Run these commands from the repository root. The Compose migrate service also runs setup before Alembic. Keep `TWERZ_WORKER_PASSWORD` separate from runtime, identity and administrator credentials. Setup creates missing roles and leaves existing passwords unchanged.

```sh
uv run --directory services/core --locked python -m twerz.setup_local
uv run --directory services/core --locked alembic upgrade head
uv run --directory services/core --locked python -m twerz.worker
```

Sign in as owner, open [Today](http://localhost:5173/today) and expand **Daily summary & worker controls**. Import synthetic invoices. The panel refreshes every 15 seconds while open. Pause with a reason, record a hold, then resume. A pending refresh hides old totals. Today continues reading live facts. The summary counts the latest promise per invoice that had a shortfall at its due date. A late receipt can close the task while preserving the miss.

Migration `0010` seeds one refresh per existing business. Phase 10A migration `0010a` schedules a fresh summary and preserves pause, retry and control history. Each relevant outbox event invalidates the projection in the same transaction. Call notes and assignments refresh Today without rebuilding tasks. A worker reads a repeatable PostgreSQL snapshot, closes the read transaction and calculates balances and task priorities. Publication applies only changed tasks, rechecks the lease, active owner and data generation, and commits the summary and audit atomically. Newer facts discard stale calculations without spending a retry. The next scheduled run is India midnight. Recovery catches up to the current day without backfilling skipped reports. No provider calls or buyer contact.

The dedicated worker login claims a 30-second lease. PostgreSQL limits worker transactions to 25 seconds. Errors and expired leases retry after a randomized delay of 2–4, 4–8, 8–16 and 16–32 seconds. After five attempts, review the error, address its cause, enter a reason without personal data and choose **Requeue failed job**. This starts a fresh attempt budget against current books. A paused business still needs **Resume worker**. Inspect the same state via authenticated `GET /api/v1/worker`.

For rollback, stop API writers and workers, drain all leases, retain a verified backup and run `uv run --directory services/core --locked alembic downgrade 0010`. Restore the matching Phase 10 API and worker together. A populated rollback preserves ledger, attempts and control history. Do not downgrade further on a populated system. Restart API processes after restores to discard cached views. Keep restore destinations isolated and workers stopped until queue state has been reviewed.

### Operate Phase 10A

Use either the foreground command above or the optional local Compose profile. The container runs without API or identity credentials. The health check reports aggregate counts and storage only. It exits nonzero on database failure, expired leases, dead letters or active lag above 60 seconds. Route sustained failures to an operator. Check worker process availability separately when no jobs are due. A health probe alone cannot prove the process is running.

```sh
docker compose --env-file .env -f infra/compose.yaml --profile worker up -d --build worker
uv run --directory services/core --locked python -m twerz.worker --health
docker compose --env-file .env -f infra/compose.yaml --profile worker stop worker
```

The worker has a 1.5 s lock timeout, a 12 s statement timeout and a 25 s transaction limit. API statements retain the 3 s limit. Two worker processes can claim different businesses. Both use the same durable PostgreSQL schedule and retry budget. Monitor refresh duration, lag, expired leases, dead letters and `queue_bytes` over time. The latter includes the queue, attempts, controls, internal tasks, summaries, outbox and their indexes. Track total database size, proof bytes, audit growth, disk space and backup age separately. No automated deletion or retention cutoffs are enabled. Archive immutable history only after an approved retention policy and a tested restore.

Today caches serialized responses per API process for up to 60 seconds, with 64 MiB total, 256 keys and 16 MiB per entry. Each read checks the live session, business, role, India day and PostgreSQL version. Cache misses recheck after building the view. A changed version returns 409 for refresh. Financial writes read the ledger directly. Private proof bytes remain in PostgreSQL under the existing scoped download controls. Use encrypted storage and backups, isolated recovery tests and retention review before any live use.

### Reproduce the Phase 10A drills

Run from `services/core` against a local test cluster with synthetic credentials. Each pytest invocation creates and drops its own test database. Run the restore drill separately with compatible `pg_dump` and `pg_restore` on PATH. It keeps the synthetic dump in memory, verifies a second isolated copy with workers paused, tests populated rollback and upgrade, and rechecks totals after resuming only that copy.

```powershell
uv run --locked pytest -q
uv run --locked pytest -qs tests/recovery_worker.py
uv run --locked pytest -qs tests/scale_worker.py
$env:TWERZ_COMPARE_BROKER = "1"
try {
  uv run --locked --group queue-benchmark pytest -qs tests/scale_worker.py
} finally {
  Remove-Item Env:TWERZ_COMPARE_BROKER
}
```

The load test seeds synthetic trusted rows directly after one API import. It measures workers at 1,000, 5,000 and 10,000 invoices with partial receipts and prints cumulative database and queue sizes before previews. At 10,000 invoices it measures a cold Today request, three waves of 20 cached reads during 1,000-row import previews and a receipt during planning. It does not measure end-to-end CSV ingestion or hosted network latency. To isolate storage for a single business, run `uv run --locked pytest -qs "tests/scale_worker.py::test_scale[10000]"` in a fresh test invocation.

The optional Docker comparison runs a loopback-only Redis container, an embedded Celery worker and a Beat scheduler. Only an empty wake-up travels through Redis. The same PostgreSQL claim and publish functions handle both paths. The broker adds a scheduling hop and has no role in durability. Keep the default PostgreSQL dispatcher unless a representative workload justifies operating another service.

## Inspect and stop

Open [service status](http://localhost:5173/status) and select Refresh. Vite forwards `/api` to FastAPI. [Liveness](http://127.0.0.1:8000/health/live) checks the API process. [Readiness](http://127.0.0.1:8000/health/ready) executes `SELECT 1`. Migration head is checked separately.

Use only synthetic data. The root `.env` supplies an explicit local environment and disposable password. Set the password before first boot. Changing it later does not rotate the existing volume's password. PostgreSQL binds to 127.0.0.1 port 55432. Other integrations stay disabled. See [identity setup](docs/ACCESS.md) for the explicit local flag and managed identity settings.

Stop Vite before rerunning verification because `npm ci` replaces dependencies. After API contract edits run `npm --prefix apps/web run generate` (use `npm.cmd` in PowerShell). Review the generated schema diff. CI runs the same verification script.

Stop the three foreground processes with Ctrl+C. Downgrading to 0001 deletes all identity and business records. Only on a disposable database, roll back Phase 04 and restore the schema with

```sh
uv run --directory services/core --locked alembic downgrade 0001
uv run --directory services/core --locked alembic upgrade head
```

To test a database outage on a disposable local stack, run `docker compose --env-file .env -f infra/compose.yaml stop db`. Check that `/health/live` still succeeds and `/health/ready` fails on the API. Run `docker compose --env-file .env -f infra/compose.yaml up -d --wait db` and confirm readiness recovers.

Run `docker compose --env-file .env -f infra/compose.yaml down` to stop Compose and preserve the named volume.

## Phase 11 local review

From `services/core`, run `uv sync --locked`, `npm ci --prefix ocr --ignore-scripts` and `uv run --locked alembic upgrade head`. The API uses local suggestions and English/Hindi OCR. No model key is needed. Run `uv run --locked python -m twerz.evaluate --blind tests/fixtures/replies-heldout.jsonl` for synthetic regression scores or add `--disabled` to check abstention.

Migration `0011` stores private OCR results and corrections. On an empty disposable installation, roll back with `uv run --locked alembic downgrade 0010a`. Populated scan history blocks downgrade. Preserve it and use a compatible forward fix. Older application readers cannot parse the new collection and issue events.
