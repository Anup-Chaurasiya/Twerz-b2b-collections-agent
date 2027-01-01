# Daily invoice sync on Windows · restricted rehearsal

This path is separate from [the fixed mock catalog](TALLY-LOCAL.md). It sends actual read-only XML requests to a loopback listener and posts normalized invoices over pinned HTTPS. Keep it disabled for customers until a named TallyPrime release and the intended Windows service account pass the acceptance run below. Use synthetic data only. No service installation or reboot is required for the repository tests.

## Scope and prerequisites

- One loaded company, one paired device and one source company reference per workspace. Use a synthetic company with bill-wise accounting, INR and complete voucher history from Books From. No carried-forward openings outside that history. The company must be loaded and the local HTTP server reachable after Windows starts. The service cannot start or unlock TallyPrime.
- The adapter requests Company and Voucher collections using fixed TDL and an IST cutoff. It expects XML v1 success envelopes, UTF-8 and eight-digit dates. It reads Sales with one debit New Ref and an explicit credit period in days, plus Receipt with one credit Agst Ref. A party ledger GUID and bill reference within its April-start financial year identify each allocation. The data contract uses that GUID as the buyer reference. Verify that any previous CSV uses the same company, ledger GUID and bill references before pairing. Do not confirm mismatched mappings.
- Cancelled voucher IDs and alteration versions are retained separately. Previously tracked cancellations and missing bills enter review. A receipt after a reference has been reused needs manual review if both sales could match. Optional vouchers, other active voucher types, partial histories, split or ambiguous references, unsupported currencies, missing terms, malformed responses and empty scans are outside this profile. The parser rejects detectable unsupported cases as a whole. It cannot infer missing opening history. Use a verified CSV instead. Caps are 8 MiB per XML response, 1,000 invoices and 1 MiB per upload. The two voucher exports must match and the company must remain unchanged.
- A reported receipt only changes the source outstanding figure. It never creates a Twerz receipt. A new opening and subsequent differences use the existing audited import decisions. Unreviewed daily snapshots hold follow-ups for the company. Review the most recent upload on its IST date. A new upload supersedes an unreviewed prior day. Signing out leaves the scoped device active until revocation, owner membership change or access expiry.
- Protocol references are [Tally XML integration](https://help.tallysolutions.com/xml-integration/), [Tally sample XML](https://help.tallysolutions.com/sample-xml/) and [Windows service startup](https://learn.microsoft.com/en-us/windows/win32/services/service-servicemain-function). The selected field names, formatting, company setup and bill semantics still need comparison against an installed release. No paid API, third-party relay or remote TDL is used.

## Prepare an isolated installation

1. Stop older API and workers. From services/core, apply `uv run --locked alembic upgrade head` to a disposable database with the existing roles. Upgrade from 0030 and check head 0031 and run matching API, worker and generated web build. Set `TWERZ_DAILY_XML=true` on this API only. Its default is false. Keep the fixture identity and synthetic catalog out of hosted environments. No Tally inbound internet port. Bind Tally to loopback or enforce that boundary with the Windows firewall. Use a private approved HTTPS origin with a trusted certificate and verify its leaf DER SHA-256 pin separately.
2. Create a dedicated restricted Windows account with Log on as a service and a loaded user profile. Provide read and execute access to an administrator-owned locked Python 3.12 runtime, the installed core package and service executable. Only that account and administrators should access the private state directory. Keep all tokens, config and DPAPI files outside Git, shared folders and diagnostics. Do not install from a user-writable checkout. Under services/core the source build uses `uv sync --offline --locked`. Verify the runtime with `python -I -B -m twerz.tally_daily --help`. The account running pairing must also run the service.
3. On an authorised release workstation, use a dedicated complete Python installation with the locked core wheel and dependencies installed under Lib\site-packages. Build the wheel from services/core with `uv build --offline --wheel`. Export the locked runtime requirements with `uv export --locked --no-dev --no-emit-project --output-file requirements.txt` in a private build copy. Install the dependencies from a verified offline wheelhouse with hashes and install the reviewed wheel without dependencies. A checkout, editable install or venv launcher alone is insufficient. Run the following from services/core with a trusted code-signing certificate in CurrentUser\My. Use a new output directory outside the runtime. No certificate, signed artifact or approval is supplied here.

~~~powershell
.\windows\Build-Daily.ps1 -RuntimeDirectory C:\Twerz\runtime -OutputDirectory C:\Release\Daily -PublisherThumbprint $publisher
~~~

The release owner distributes the signed installer, signed EXE and complete runtime with a separately approved publisher thumbprint, both file hashes and runtime tree hash. Verify the installer hash and Authenticode signature **before** running it. Require the approved publisher, valid chain, locked ACLs and unmodified runtime. Recheck certificate validity for each update. The build does not use a remote timestamp service.

4. As the device account, run `python -I -B -m twerz.tally_daily identify --xml-port 9000` against the authorised loopback company. In Invoice imports → TallyPrime daily sync, verify the business, enter its company GUID and the matching CSV company reference, then explicitly approve pairing. The code expires in five minutes. Put the device ID, GUID, Twerz HTTPS hostname, approved lowercase pin, ports and start hour in a private JSON file. Example placeholders follow.

~~~json
{
  "host": "api.example.invalid",
  "port": 443,
  "pin": "<64 lowercase hex digits>",
  "xml_port": 9000,
  "hour": 9,
  "generation": "<device ID>",
  "guid": "<company GUID>"
}
~~~

5. Pair at the private terminal with the account's locked Python executable. Use absolute local paths. Enter the code at the hidden prompt. If interrupted, revoke and issue a new code. The service uses the encrypted state, not the JSON file. Copy the verified signed service EXE to C:\Twerz\TwerzDaily.exe and keep the signed installer at C:\Release\Daily. The first daily check is due at or after the configured IST hour. The default is 09:00. A successful check stages one snapshot for that day. A manual once call obeys the same checkpoint.

~~~powershell
python -I -B -m twerz.tally_daily pair C:\TwerzPrivate\device.dpapi --config C:\TwerzPrivate\config.json
python -I -B -m twerz.tally_daily once C:\TwerzPrivate\device.dpapi
~~~

6. In an authorised administrator window, use the reviewed installer. Run first with -WhatIf. Supply the independently verified service executable hash and the same dedicated account. Remove -WhatIf only for an approved service installation. The installer sets Automatic startup and bounded service recovery actions. It starts the service immediately.

~~~powershell
C:\Release\Daily\Install-Daily.ps1 -ServiceExe C:\Twerz\TwerzDaily.exe -ApprovedSHA256 $approvedHash -PublisherThumbprint $publisher -RuntimeSHA256 $runtimeHash -Python C:\Twerz\runtime\python.exe -Checkpoint C:\TwerzPrivate\device.dpapi -Account (Get-Credential) -WhatIf
Get-Service -Name TwerzDaily
~~~

## Inspect, recover and retire

The service checks eligibility every five minutes. Connection or parsing failures retry after 1, 2, 4, 8, 16, 32 and then 60 minutes. A rejected upload or wrong certificate pin stops the service for intervention. The encrypted pending report survives process exit. Retries reuse the exact content until acknowledged. A new business day discards the prior pending report and uses a new full scan when due. The API verifies the generation, credential, source, membership and access, refuses rewinds and accepts identical same-day replays once. It never queues missed days.

In a disposable sandbox compare original amounts, open amounts, due dates, counts, identities and cancellations against an independent export. Close the browser, restart the service during a failed upload, restore connectivity, then reboot the sandbox PC with no browser session. Verify automatic startup and a single new upload once the company is available. Check Last upload and Review invoices in the owner panel. Confirm only after reconciling. Repeat for an amended voucher, revoked membership, switched company and offline day. Escalate discrepancies to the owner. Share only service state, version, elapsed time and redacted failure category.

For updates verify the new package in a separate locked directory with the installer’s `-VerifyOnly` option and approved hashes. Stop TwerzDaily, preserve the old package, switch the complete files at the registered paths, verify again and start. If startup fails, stop and restore the matched previously verified package only if compatible with 0031. Never restore an older checkpoint. For compromise, certificate rotation, device replacement or removal, revoke in the owner panel, verify denial, stop the service, then remove the registration with `sc.exe delete TwerzDaily` if retiring it. Retire the private device state under the retention policy. Re-pair the same company using a new device ID and protected file. An unresolved hold requires a current reviewed replacement report. Use reviewed CSV for continuity and never remove holds by editing history. Disable the flag and retain 0031 on rollback. Downgrade to 0030 refuses populated device history. Restore a previous matched build only on an isolated clean database after successful rollback.

## Owner controls and failure recovery

Owners can open More → TallyPrime or Invoice imports → TallyPrime daily sync when the rehearsal flag is enabled. Check the business, company GUID and CSV mapping before issuing the single-use code. A typo can be corrected after revoking an unused enrolment. After any report, only a fresh pairing to that same source is allowed. Keep another company in its own workspace. Never pool two companies under one source reference.

The service polls over pinned TLS every five minutes when healthy. The response can supply only a full-scan request ID. Contact older than 15 minutes shows offline. Contact alone never advances trust. **Request full rescan** pauses affected follow-ups immediately and replaces the next scheduled read, even on a completed day. Refresh status after an uncertain action. Review the comparison by buyer and bill, check original amounts, dates, principal and any CSV links. The device reads snapshots. Twerz cannot see a local edit made after the last read. Freeze edits through confirmation or request another scan if anything changed. A new request or upload invalidates the earlier preview. Confirming a difference preserves the existing ledger. Open flagged invoices to investigate, then recheck current books. Only a clean review advances the trusted date. From IST midnight the previous report is stale for active sync until a new review. A device cannot approve or allocate cash.

Each upload is one bounded page. The API checks the body length, SHA-256 sent by the service, source scope, current IST day and canonical fingerprint. Hosted intake requires the checksum, source start date, ledger GUIDs and UTC observation. A truncated page never stages. Same-day retries replay the sealed report. An acknowledged but interrupted upload returns the original acknowledgement. A superseded ticket or unaccepted observation older than 15 minutes requires a new read. The device discards that pending report only on a definitive refresh response, a new request or a new day. After a rewind, changed source identity or changed Books From, verify the original source and clock before restarting. Do not lower the watermark. A different GUID, optional vouchers, a split, on-account amount or ambiguous receipt requires correcting the source selection or using reviewed CSV. No Tally writes.

For CSV continuity revoke first. Use an export at least as recent as the pending day, for the same company, with ledger GUIDs and bill references preserved. A new confirmed CSV replaces the pending device hold. Missing or changed rows still need ordinary reconciliation. Never confirm a mismatched mapping or replay a backlog. Disable the flag only after revocation and handoff. Existing report and audit history stays private. On a clean database only, with writers stopped, use `uv run --locked alembic downgrade 0030` and matching prior binaries. Keep populated databases at 0031 and fix forward.

## Physical acceptance with the owner

**Candidate only** — [TallyPrime Release 6.2](https://help.tallysolutions.com/tallyprime-features-release-wise/) on Windows 11 x64. Verify the exact installed release and build in Help/About and Windows build with winver. The comparison checks the declared release, not the installed binary. No compatibility claim. If a different version is available, review the XML profile and control schema for it first. Use only a separately authorised disposable synthetic INR company and private staging origin. Keep the owner, approvals, build hashes, service account checks, timings and independent evidence outside Git. The owner must provide the machine, approved release signer and sandbox access, never passwords or data in chat.

1. Freeze edits at one IST cutoff. Independently export the sales register, bill-wise outstanding, allocations and cancelled vouchers through TallyPrime. Include fully settled bills as zero and separately verify the absence of carried openings. Have a second person reconcile ledger and voucher GUIDs, issue and due dates, credit periods, original and open paise and cancelled IDs. Do not derive the control from connector output. Save a private UTF-8 CSV with this exact header, one row per active sale or cancelled voucher (including cancelled receipts). The examples are invented. Use the actual synthetic GUIDs and dates. For cancellations leave the last seven fields blank.

~~~csv
release,guid,as_of,voucher,status,ledger,fy,reference,issued,due,original_paise,open_paise
6.2,company-001,2026-12-30,voucher-1,bill,ledger-123,2026,Sale-123,2026-04-01,2026-05-01,8000000,7000000
6.2,company-001,2026-12-30,voucher-2,cancelled,,,,,,,
~~~

2. Use the locked runtime as the dedicated account. This command performs a fresh loopback read only. It reports minutes, counts and discrepancies without balances. Require exit 0, identical bill and cancellation sets, zero differences and exact original and open totals. A malformed export or unsupported exception fails the check. Independently verify the owner preview against that same control before confirmation. Record elapsed time through review separately.

~~~powershell
C:\Twerz\runtime\python.exe -I -B -m twerz.tally_compare C:\TwerzPrivate\control.csv --day 2026-12-30 --guid company-001 --xml-port 9000
if ($LASTEXITCODE) { throw 'Stop and reconcile the source.' }
~~~

3. Rehearse signing and installation above. Reject altered files and a wrong pin. With the browser closed interrupt a synthetic upload, restart TwerzDaily, reconnect and verify one report. Repeat after an authorised Windows reboot without signing in to Twerz. Check automatic startup and the offline warning while Tally is unavailable. Load and unlock the company if required, then verify one new upload and no automatic confirmation.
4. Repeat the independent comparison after a changed voucher, cancelled sale and receipt, missing bill, duplicate receipt, April rollover and approved bank match. A reported ₹70,000 opening on ₹80,000 stays ₹70,000 on replay. A later ₹30,000 bank allocation leaves ₹40,000 even when the next scan also reports ₹40,000. Check a switched company, restored backup, membership removal, revoke, replacement, signed update, rollback and uninstall. Require denial of old credentials and stale previews. Record all exceptions and stop on unexplained deltas, surprise traffic, duplicate effects or lost holds. Keep daily sync disabled pending independent sign-off.

## Local replay

From services/core, use the project’s disposable PostgreSQL roles and synthetic credentials. Build apps/web before Chrome.

~~~powershell
.venv/Scripts/python.exe -B -m pytest -q --tb=short --show-capture=no --maxfail=2 tests/test_daily.py tests/test_daily_xml.py tests/test_tally.py tests/test_tally_connector.py tests/test_tally_imports.py tests/test_import_receipt_replay.py tests/test_health.py tests/test_imports.py tests/test_bank.py tests/test_today.py tests/test_mail.py tests/test_worker.py tests/test_pilot_review.py
uv run --offline --locked --with playwright==1.56.0 pytest -q tests/browser_tally.py --tb=short --show-capture=no
.venv/Scripts/mypy.exe src migrations tests
.venv/Scripts/ruff.exe check src/twerz/daily.py src/twerz/tally_daily.py src/twerz/tally_xml.py src/twerz/tally_compare.py src/twerz/book_store.py src/twerz/imports.py src/twerz/books.py src/twerz/api.py src/twerz/today.py src/twerz/mail.py src/twerz/review.py src/twerz/worker.py migrations/versions/0031_daily_sync.py tests/test_daily.py tests/test_daily_xml.py tests/browser_tally.py tests/test_health.py
.venv/Scripts/ruff.exe format --check src/twerz/daily.py src/twerz/tally_daily.py src/twerz/tally_xml.py src/twerz/tally_compare.py src/twerz/book_store.py src/twerz/imports.py src/twerz/books.py src/twerz/api.py src/twerz/today.py src/twerz/mail.py src/twerz/review.py src/twerz/worker.py migrations/versions/0031_daily_sync.py tests/test_daily.py tests/test_daily_xml.py tests/browser_tally.py tests/test_health.py
~~~

From apps/web run `npm run generate -- --check`, `npm run typecheck`, `npm run lint`, `npm run test` and `npm run build`. From the root run the two [reference checks](../../Twerz-Start/START-HERE.md#local-reference-only) and `git diff --check`.
