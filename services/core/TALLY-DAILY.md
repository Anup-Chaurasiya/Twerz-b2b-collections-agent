# Daily invoice sync on Windows · restricted rehearsal

This path is separate from [the fixed mock catalog](TALLY-LOCAL.md). It sends actual read-only XML requests to a loopback listener and posts normalized invoices over pinned HTTPS. Keep it disabled for customers until a named TallyPrime release and the intended Windows service account pass the acceptance run below. Use synthetic data only. No service installation or reboot is required for the repository tests.

## Scope and prerequisites

- One loaded company, one paired device and one source company reference per workspace. Use a synthetic company with bill-wise accounting, INR and complete voucher history from Books From. No carried-forward openings outside that history. The company must be loaded and the local HTTP server reachable after Windows starts. The service cannot start or unlock TallyPrime.
- The adapter requests Company and Voucher collections using fixed TDL and an IST cutoff. It expects XML v1 success envelopes, UTF-8 and eight-digit dates. It reads Sales with one debit New Ref and an explicit credit period in days, plus Receipt with one credit Agst Ref. A party ledger GUID and unique bill reference identify each allocation. The data contract uses that GUID as the buyer reference. Verify that any previous CSV uses the same company, ledger GUID and bill references before pairing. Do not confirm mismatched mappings.
- Cancellations disappear from the incoming set. Missing previously tracked bills enter import review. Optional vouchers, other active voucher types, partial histories, split or ambiguous references, unsupported currencies, missing terms, malformed responses and empty scans are outside this profile. The parser rejects detectable unsupported cases as a whole. It cannot infer missing opening history. Use a verified CSV instead. Caps are 8 MiB per XML response, 1,000 invoices and 1 MiB per upload. The two voucher exports must match and the company must remain unchanged.
- A reported receipt only changes the source outstanding figure. It never creates a Twerz receipt. A new opening and subsequent differences use the existing audited import decisions. Unreviewed daily snapshots hold follow-ups for the company. Review the most recent upload on its IST date. A new upload supersedes an unreviewed prior day. Signing out leaves the scoped device active until revocation, owner membership change or access expiry.
- Protocol references are [Tally XML integration](https://help.tallysolutions.com/xml-integration/), [Tally sample XML](https://help.tallysolutions.com/sample-xml/) and [Windows service startup](https://learn.microsoft.com/en-us/windows/win32/services/service-servicemain-function). The selected field names, formatting, company setup and bill semantics still need comparison against an installed release. No paid API, third-party relay or remote TDL is used.

## Prepare an isolated installation

1. Stop older API and workers. From services/core, apply `uv run --locked alembic upgrade head` to a disposable database with the existing roles. Check head 0027 and run matching API, worker and generated web build. Set `TWERZ_DAILY_XML=true` on this API only. Its default is false. Keep the fixture identity and synthetic catalog out of hosted environments. No Tally inbound internet port. Bind Tally to loopback or enforce that boundary with the Windows firewall. Use a private approved HTTPS origin with a trusted certificate and verify its leaf DER SHA-256 pin separately.
2. Create a dedicated restricted Windows account with Log on as a service and a loaded user profile. Provide read and execute access to an administrator-owned locked Python 3.12 runtime, the installed core package and service executable. Only that account and administrators should access the private state directory. Keep all tokens, config and DPAPI files outside Git, shared folders and diagnostics. Do not install from a user-writable checkout. Under services/core the source build uses `uv sync --offline --locked`. Verify the runtime with `python -I -B -m twerz.tally_daily --help`. The account running pairing must also run the service.
3. In a controlled build directory compile the service from services/core with the .NET Framework compiler. Have a release owner verify the package, sign the build and distribute an independently approved hash before installation. No signed artifact is supplied here.

~~~powershell
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /r:System.ServiceProcess.dll /out:TwerzDaily.exe windows\TwerzDaily.cs
~~~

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

5. Pair at the private terminal with the account's locked Python executable. Use absolute local paths. Enter the code at the hidden prompt. If interrupted, revoke and issue a new code. The service uses the encrypted state, not the JSON file. The first daily check is due at or after the configured IST hour. The default is 09:00. A successful check stages one snapshot for that day. A manual once call obeys the same checkpoint.

~~~powershell
python -I -B -m twerz.tally_daily pair C:\TwerzPrivate\device.dpapi --config C:\TwerzPrivate\config.json
python -I -B -m twerz.tally_daily once C:\TwerzPrivate\device.dpapi
~~~

6. In an authorised administrator window, use the reviewed installer. Run first with -WhatIf. Supply the independently verified service executable hash and the same dedicated account. Remove -WhatIf only for an approved service installation. The installer sets Automatic startup and bounded service recovery actions. It starts the service immediately.

~~~powershell
.\windows\Install-Daily.ps1 -ServiceExe C:\Twerz\TwerzDaily.exe -ApprovedSHA256 $approvedHash -Python C:\Twerz\runtime\Scripts\python.exe -Checkpoint C:\TwerzPrivate\device.dpapi -Account (Get-Credential) -WhatIf
Get-Service -Name TwerzDaily
~~~

## Inspect, recover and retire

The service checks eligibility every five minutes. Connection or parsing failures retry after 1, 2, 4, 8, 16, 32 and then 60 minutes. A rejected upload or wrong certificate pin stops the service for intervention. The encrypted pending report survives process exit. Retries reuse the exact content until acknowledged. A new business day discards the prior pending report and uses a new full scan when due. The API verifies the generation, credential, source, membership and access, refuses rewinds and accepts identical same-day replays once. It never queues missed days.

In a disposable sandbox compare original amounts, open amounts, due dates, counts, identities and cancellations against an independent export. Close the browser, restart the service during a failed upload, restore connectivity, then reboot the sandbox PC with no browser session. Verify automatic startup and a single new upload once the company is available. Check Last upload and Review invoices in the owner panel. Confirm only after reconciling. Repeat for an amended voucher, revoked membership, switched company and offline day. Escalate discrepancies to the owner. Share only service state, version, elapsed time and redacted failure category.

For updates stop TwerzDaily, verify a matched signed package and approved hash, switch binaries and start again. For compromise, certificate rotation, device replacement or removal, revoke in the owner panel, verify denial, stop the service, then remove the registration with `sc.exe delete TwerzDaily` if retiring it. Retire the private device state under the retention policy. Re-pair the same company using a new device ID and protected file. An unresolved hold requires a current reviewed replacement report. Use reviewed CSV for continuity and never remove holds by editing history. Disable the flag and retain 0027 on rollback. Downgrade to 0026 refuses populated device history. Restore a previous matched build only on an isolated clean database after successful rollback.
