# VasooliGuard local stack

Use the application root. The earlier `frontend/` and `backend/` starters are independent.
Install Docker with Compose v2 or newer (Linux containers), uv 0.13.17 and Node 26.13.0 LTS with npm 11.20.0. uv can download Python 3.12.16. The first run needs registry access.

## Windows PowerShell

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
docker compose --env-file .env -f infra/compose.yaml up -d --wait db
docker compose --env-file .env -f infra/compose.yaml run --build --rm migrate
uv run --no-project --python 3.12.16 scripts/verify.py
```

Start each command in a separate PowerShell terminal at the root.

```powershell
uv run --directory services/core --locked uvicorn twerz.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
uv run --directory services/core --locked python -m twerz.worker
npm.cmd --prefix apps/web run dev
```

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

## Inspect and stop

Open [service status](http://localhost:5173/status) and select Refresh. Vite forwards `/api` to FastAPI. [Liveness](http://127.0.0.1:8000/health/live) checks the API process. [Readiness](http://127.0.0.1:8000/health/ready) executes `SELECT 1`. Migration head is checked separately. The idle worker logs startup and shutdown to its terminal.

Use only synthetic data. The root `.env` supplies an explicit local environment and disposable password. Set the password before first boot. Changing it later does not rotate the existing volume's password. PostgreSQL binds to 127.0.0.1 port 55432. Other integrations stay disabled. See [identity setup](docs/ACCESS.md) for the explicit local flag and managed identity settings.

Stop Vite before rerunning verification because `npm ci` replaces dependencies. After API contract edits run `npm --prefix apps/web run generate` (use `npm.cmd` in PowerShell). Review the generated schema diff. CI runs the same verification script.

Stop the three foreground processes with Ctrl+C. Downgrading to 0001 deletes all identity and business records. Only on a disposable database, roll back Phase 04 and restore the schema with

```sh
uv run --directory services/core --locked alembic downgrade 0001
uv run --directory services/core --locked alembic upgrade head
```

To test a database outage on a disposable local stack, run `docker compose --env-file .env -f infra/compose.yaml stop db`. Check that `/health/live` still succeeds and `/health/ready` fails on the API. Run `docker compose --env-file .env -f infra/compose.yaml up -d --wait db` and confirm readiness recovers.

Run `docker compose --env-file .env -f infra/compose.yaml down` to stop Compose and preserve the named volume.
