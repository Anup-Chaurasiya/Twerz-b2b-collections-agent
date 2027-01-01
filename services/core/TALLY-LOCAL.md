# E02A–C · Windows pairing and mock snapshot imports

The Windows connector checks device identity against invented XML responses. E02B reads a fixed local catalog of synthetic snapshots on the server. No TallyPrime installation, actual company, network export or paid service is involved. Never use a customer database. The reviewed CSV route remains available.

## Rehearse

Use a disposable PostgreSQL cluster configured for UTC with the project's local roles and synthetic environment. From services/core, run the following in the locked Windows Python 3.12 environment.

```powershell
.venv/Scripts/python.exe -m pytest -q tests/test_tally.py tests/test_tally_connector.py tests/test_tally_imports.py tests/test_import_receipt_replay.py
```

The Windows test runs the connector as a separate process, creates short-lived local TLS material and supplies a loopback XML fixture. For the owner screen build apps/web, then run `uv run --locked --with playwright==1.56.0 pytest -q tests/browser_tally.py` with Chrome installed.

## Owner and device

On an isolated local installation apply Alembic 0023 → 0024 → 0025 → 0026 → 0027 → 0028 → 0029 → 0030 → 0031 before starting matching services. Use local fixture identity, an existing synthetic workspace without trial terms and the owner role. Open Invoice imports → TallyPrime · Local test. Check the displayed business ID and choose Demo Components by stable ID. Confirm the combination and create the five-minute code. Keep the page open. Never put codes in arguments, logs or files.

The test harness in tests/test_tally_connector.py demonstrates the exact invocation. With equivalent synthetic servers, use `python -m twerz.tally_connector pair --business <uuid> --api-port <port> --xml-port <port> --certificate <local-pem> --store <new-local-file>`. Enter the code at the prompt. Use the same arguments with `contact` to perform one heartbeat. Both ports must be on 127.0.0.1. The API requires a pinned, self-signed test certificate valid for that IP. Use a private local directory outside Git. Windows DPAPI binds the stored credential to the current user.

## Preview and confirm

After pairing, refresh device status. Within five minutes of contact, choose a mock snapshot and select **Preview snapshot**. The owner can inspect the counts, expand buyers and compare reported and tracked INR balances. The fixed mock source advances when a newer revision starts staging. An older revision cannot replace it. Use a fresh disposable workspace to repeat the sequence from the beginning.

| Revision | Synthetic observations | Expected result |
| --- | --- | --- |
| 1 · 14 Dec 2026 | Three invoices for ₹3,40,000 open | DEMO-080 opens at ₹70,000 of ₹80,000. Confirm twice and check that the opening is preserved. |
| 2 · 18 Dec | B reports ₹40,000 outstanding | A prior verified allocation of ₹30,000 makes the row unchanged. Without it, review the difference and retain ₹70,000. |
| 3 · 19 Dec | A cancelled and C absent | Keep both invoices and review them in Today. |
| 4 · 20 Dec | Split voucher, ambiguous references, unsupported amounts, modes, currency and credit entries | Inspect buyer exceptions. Confirmation stays blocked. |
| 5 · 21 Dec | Corrected export with another DEMO-080 from a different fiscal year | Track the two bills separately. |

**Mapping.** The server resolves the active paired fixture to DEMO (fixture-a) or DEMO-B (fixture-b). Both display as Demo Components. Source identity includes the business, company, fiscal year, voucher, ledger and bill reference. The application compares invoices by ledger, April-start year and bill within that company. Versions, original terms, UTC observation times and source amounts are retained with the preview. Dates use ISO calendar days, amounts use decimal INR strings with at most two fractional digits, and ledger comparisons use integer paise. Split or conflicting identities block the entire snapshot. Review flagged source entries and use a corrected snapshot. CSV matches require explicit owner acknowledgement. To decline the mapping, leave the preview without confirming.

**Durability.** Each page holds at most two fixture rows, capped at 50 pages per snapshot and 64 KiB per page. An interrupted preview reuses matching checksummed pages under the same paired generation. Changing device, source revision or books requires fresh review. Reconnect before retrying an uncertain request. A confirmation writes through the existing import transaction. Only a fully reconciled confirmation advances trust. Missing, cancelled and changed rows enter existing reconciliation without posting receipts. Audit and outbox records contain no balances. Synthetic pages stay in the disposable database until teardown.

## Recovery

Refresh status after a timeout. Cancel a pending code or revoke a paired device if the response or protected file was lost. A repeated issuance request cannot reveal an old code. Five minutes without a heartbeat shows offline. A different recognised fixture invalidates the pairing. Unknown XML stops the connector without updating contact. Revoke before changing the fixture or rotating the credential, then pair afresh with a new store file. Stop the connector and dispose of the old protected file after revocation.

To disable, revoke, stop the process and disable local fixture identity. Retain 0031 and the audit history. Downgrade to 0025 refuses mock import history. The previous API expects 0030 and rejects a mismatched hosted schema. Do not run an older API against active mock previews. Never expose the fixture services or reuse their credentials. Dispose of the entire synthetic environment after rehearsal.

## E02C · Recovery rehearsal

**Installation and update integrity.** This source checkout is a test harness. This mock catalog has no Windows service. The [daily XML service](TALLY-DAILY.md) uses a separate device credential. Use a disposable Windows profile, Python 3.12.16, PostgreSQL 19.0 in UTC and a dedicated local database. Keep lockfiles and the API, worker and web build together. From services/core run `uv sync --locked --offline` with a prepared cache. From root run `npm.cmd --prefix apps/web ci --offline --ignore-scripts` and `npm.cmd --prefix apps/web run build` in the isolated copy. Initialise only the disposable database roles with `python -m twerz.setup_local` in the locked environment. Stop API and workers before `uv run --locked alembic upgrade head` from services/core. Check `uv run --locked alembic current --check-heads` for 0028, then start the matched API and worker before the web client. Keep local fixture identity and integrations off outside this isolated rehearsal.

For a future offline distribution, require the approved version, signer and SHA-256 digest from an independent release record. Verify the signature and pinned signer of the installer with `Get-AuthenticodeSignature -LiteralPath $package` and compare `(Get-FileHash -Algorithm SHA256 -LiteralPath $package).Hash` with the approved digest before use. Reject an unsigned, mismatched, stale or unapproved build. Never take an update URL from XML. Retain the verified previous package privately. No such package was distributed or tested.

**Scheduled mock refresh.** Run one local API process with ASGI lifespan enabled. Use the paired Windows user's existing connector arguments with `watch` in place of `contact` to check identity immediately and every two minutes. Keep that terminal running. Ctrl+C stops it. A failed contact stops the loop. No service is installed. Contact alone never imports books or advances trust.

1. Confirm the opening manually. Select that revision and choose **Check every minute**. The initial preview must be unchanged. Wait for **Pause refresh** and the next check time. After that the local API checks the selected immutable revision every 60 seconds, even with the panel or browser closed. The fixture never advances itself.
2. Reopen the panel to check the schedule or choose **Pause refresh** before changing revisions. Each run verifies the initiating session, selected business, owner membership, device generation and fresh contact. The API retries transient database or I/O failures after 5, 10 and 20 seconds using the same preview ID. A changed snapshot, lost access or exhausted retries stops automatic work. Only an owner can confirm.
3. After five minutes without contact, imports are blocked. Restore the loopback fixtures, restart `watch`, refresh status and run **Full rescan**. Inspect the checkpoint and any differences. Signing out, session expiry or restarting the local API ends the schedule. After an interruption restart the matching build against the retained database, verify health, rescan and explicitly start again. No missed intervals are replayed. Do not use multiple API processes for this rehearsal.

**Reconciliation.** Compare both the company and the bill breakdown at the displayed IST business date. The checkpoint tracks the highest staged revision across replacements. A rewind or changed content at that revision is rejected. Check the company, fiscal year and source history. Obtain a consistent current export before using **Full rescan**. This rereads all rows, verifies the immutable pages and recalculates balances. A preview pauses affected follow-ups immediately. An ambiguous export pauses the company. Work through the owner review, or resume reviewed CSV with the same identities at an equal or later cutoff. Committed differences enter ordinary invoice review. Confirmation advances trust only when every row is new or unchanged and totals match. A cancelled voucher or a lower amount never posts a receipt.

Run the Windows test above. The separate CLI processes use a disposable DPAPI store and pinned loopback TLS. The owner API reads the fixed catalog. On 19 Dec expect A cancelled, B short by ₹30,000 in the export and C absent. After outage, company change, revocation and replacement, a rewind to 1 and a changed revision 3 must fail. After verifying and allocating the synthetic R2 once, revision 5 restores A and C and adds the prior-year B. Expect four bills, ₹3,80,000 reported and tracked, ₹30,000 allocated and no unresolved differences. A repeat must leave all four unchanged.

**Support and removal.** The local operator pauses refresh, checks device health, checkpoint and last trusted time, then escalates unresolved drift to the owner. Share only versions, elapsed minutes, health category, checkpoint number and HTTP status. Never send XML, balances, IDs, codes, tokens, screenshots or the protected store. For rotation or replacement revoke first, verify denial, issue a new code and pair to a new user-protected file. Inspect a full scan before confirming. For uninstall pause refresh, revoke, stop connector invocations, remove any locally configured schedule and retire only that test profile’s protected file, certificate and installation. Keep audit and checkpoint history under the approved retention policy.

**Rollback.** Disable the fixture and keep 0028. The 0026 migration reads existing previews, invalidates affected caches and schedules recomputation without rewriting history. Downgrade to 0025 refuses any Tally import history. Earlier binaries lack preview holds. Use a matched earlier build only on an isolated empty rehearsal after a successful schema downgrade. Never downgrade around the refusal or overwrite later receipts.
