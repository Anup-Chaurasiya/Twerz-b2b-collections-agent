# Twerz assisted service

This is a local rehearsal with synthetic data. No checkout, automatic charge, automatic refund or external support message runs here. The proposed ₹1,499 price is a hypothesis for one business for 30 days. An invitation-only workspace with existing access keeps its agreed terms. Self-registration uses the existing eligible 14-day trial. The separate 30-day pilot measurement in [PILOT.md](../../PILOT.md) does not grant access.

## First session with the owner

1. Confirm authority and agree on the participating business, staff roles, service hours, support contact, price, taxes, cancellation and record retention before intake. Give each person their own sign-in. Keep customer documents and bank details out of support messages.
2. Check the selected business and access end time in India. In Imports, map a CSV and compare the preview to the books before confirmation. Resolve conflicts at source. Use CSV when daily sync is unavailable.
3. In Today, open one buyer, inspect the reason and check for a hold. A promise or screenshot leaves principal open. Only approved allocations against verified bank evidence count. Review unmatched credits separately in Bank.
4. Open Results from More on a phone. Check the cutoff. Search by buyer, invoice or company. Select a total, inspect its contributing invoices and open the ledger. Held balances and promises can overlap. Refresh stale books before relying on totals. Confirm opening balances only once. Pilot enrolment is a separate authorised action.
5. Demonstrate Account → Renewal and support. Show the owner where to check replies and when access ends. Agree a private channel for payment verification and urgent issues before any live use.

## Service desk

| Situation | Action and verification |
| --- | --- |
| Paid renewal | The owner opens the 30-day offer in Account and confirms the price. In Administration → Requests, check the business ID, owner request, amount, currency and settled status independently. Use a unique opaque internal verification ID for that settlement. Record only verified settlement. Never substitute an unpaid exception, direct grant, screenshot, buyer transfer or promise. Refresh both views and check the dates. |
| Early or late settlement | The server adds 720 hours to the later of existing expiry and activation. After expiry, normal writes pause until verification. A repeated confirmation must show one grant. A conflicting ID, amount, role, business or version requires review. Do not create another reference to force a retry. |
| Missing payment or cancellation | Leave unverified orders pending or decline with a reason. Owners can withdraw pending orders. Review late money against a withdrawn order privately. Paid cancellation preserves the paid period. There is no automatic renewal. A new paid term needs a fresh owner request. |
| Refund | The owner requests help. Staff independently verify the completed refund, open the approved request under Closed and record its amount and unique verification ID. Partial refunds preserve access. A full refund removes that term immediately, preserving other valid periods. Check net settled revenue against private records. A refund record never initiates a transfer. |
| Support or error | Choose Get support, describe the screen and time without secrets, then check Your requests. Staff reply and resolve in Requests. Refresh after a connection failure and retry only the unchanged action. For unexpected access, an incorrect demand or a money discrepancy, stop the affected workflow and escalate privately to the designated operator under [Operations](../../infra/OPERATIONS.md). |
| Exit | Withdraw pending orders and cancel the paid term. In Results, open each invoice, choose Export case and download the ZIP from Private exports. Store it privately, check the manifest and missing evidence, and regenerate after corrections. It expires after seven days. Each download needs a fresh ticket. The archive makes no guarantee of legal completeness. If Results is unavailable, arrange an authorised assisted export before closure. Confirm handover, revoke access and handle deletion separately under agreed retention rules. Expiry alone never deletes records. |

## Contribution per paying business over 30 days

Illustration only. These are planning assumptions in INR, with no vendor quotes or measured customer usage. Allocate shared operating costs across paying accounts, including work supporting trials. Use net verified subscription revenue after refunds. Exclude buyer collections entirely.

| Item | Example basis | INR |
| --- | --- | ---: |
| Proposed revenue | One term before tax adjustments | 1,499 |
| Model | 100 assisted reviews at ₹1 | 100 |
| Email | 100 messages at ₹0.10 | 10 |
| Hosting and storage | ₹2,000 shared across ten payers | 200 |
| Support | 45 minutes at ₹400 per hour | 300 |
| Contribution before other costs | ₹1,499 less ₹610 | 889 |

At two hours of support the same example leaves ₹389. Actual model rates, token mix, email volume, hosting, storage, support time, payment fees, refunds, taxes and acquisition cost remain unknown. Track staff minutes, invoices and usage privately. Recalculate after each term. Missing evidence or no payers means measured contribution is unknown. Do not present the example as profit.

## Change and rollback

Apply 0033 after 0032 with matching API, worker and web builds. No new secrets or dependencies. Keep provider flags off. Reuse the existing platform role with MFA, tenant Results allowlist, private object store and worker. Verify readiness, term history and owner export before enabling any workspace. Keep independent verification records private. The application checks references and permissions but cannot authenticate an external bank settlement.

Stop writers and workers before rollback. On an empty commercial history, run `uv run --locked alembic downgrade 0032` from services/core and restore the matching builds. Populated history blocks downgrade. Use a forward fix or an approved, reconciled restore. The earlier version lacks the Today staff guard and expired export support. Keep affected access disabled until reverified.

Live use remains on hold for agreed terms and tax treatment, verified settlement and refund procedures, staffed contacts, approved retention and exit handling, private storage and restore proof, physical phone testing, hosted identity and staging checks, provider eligibility and authorised pilot evidence. Recurring billing, forecasts and public launch are separate.

## Reproduce the local checks

Use the locked project environments, local test PostgreSQL, Chrome, cached Playwright and synthetic credentials. The PostgreSQL fixture creates and drops disposable databases. Run the reference with the project interpreter on PATH from the repository root.

```powershell
python -B -m unittest discover -s Twerz-Start/reference -v
python -B Twerz-Start/reference/case.py
Set-Location apps/web
npm.cmd run generate -- --check
npm.cmd run typecheck
npm.cmd run lint
npm.cmd test
npm.cmd run build
Set-Location ../../services/core
.venv/Scripts/python.exe -B -m pytest -q --tb=short --show-capture=no tests/test_assisted.py tests/test_platform.py tests/test_results.py tests/test_signup.py tests/test_health.py
.venv/Scripts/mypy.exe src/twerz/workspace_requests.py src/twerz/access.py tests/test_assisted.py migrations/versions/0033_assisted.py
.venv/Scripts/ruff.exe check src/twerz/access.py src/twerz/workspace_requests.py src/twerz/api.py tests/test_assisted.py tests/test_health.py migrations/versions/0033_assisted.py ../../apps/web/browser_signup.py ../../apps/web/browser_review.py
$env:PYTHONPATH='tests'
$env:TWERZ_REVIEW_SHOTS=Join-Path $env:TEMP ("twerz-step6-"+[guid]::NewGuid())
uv run --locked --offline --with playwright==1.56.0 pytest -q --tb=short --show-capture=no ../../apps/web/browser_signup.py ../../apps/web/browser_review.py
```
