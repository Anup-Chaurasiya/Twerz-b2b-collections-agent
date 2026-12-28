# UI-12 · Desktop and phone review · 28 December 2026

The local review uses a disposable PostgreSQL database, synthetic people, an injected India clock and a fake scanner. No messages were sent. The landing palette and local Newsreader and DM Sans fonts remain in use.

## Evidence

| Story | What was checked |
| --- | --- |
| S1 | [Fresh owner](fresh.png) accepts a setup code, creates an operator code and the operator joins. Access tests cover denied roles and independent tenants. |
| S2 | Accounts previews and confirms three invoices twice. [The earlier review](../ui04/before-review-360.png) showed both totals. [The new review](verify.png) keeps both ₹3,50,000 amounts, adds source row numbers and identifies step 3 of 4. |
| S3 | [Earlier phone](../ui05/before-360.png) used a separate counts row. [Current phone](today-360.png) puts counts in the list controls and gives the first decision a full-width action. [Desktop](today-1366.png) · [Hindi](hindi.png) · [Landscape](landscape.png) · [Long history](history.png) |
| S4 | The reported payment leaves ₹2,40,000 open. R1 approval leaves ₹1,40,000. The owner explicitly resolves the linked claim. |
| S5 | [Monday review](shortfall.png) shows ₹20,000 missed and ₹50,000 still owed after R2. The separate ledger tests cover late payment and preservation of the original miss. |
| S6 | The owner opens the missing challan issue, assigns it, uploads and checks synthetic proof, records acknowledgement and releases the hold. ₹30,000 remains open. Service tests exercise simulated dispatch. |
| S7 | R1 and R2 are approved. R3 has no invoice preselected. The bank tests cover reversal and replay in a separate scenario. |
| S8 | [Results](results.png) reconciles ₹1,60,000 unique credits, ₹1,30,000 allocated, ₹30,000 unmatched and ₹2,20,000 open. A worker builds the case and the browser downloads the ZIP. Monday’s stale report hides totals before refresh. |

## Accessibility and recovery

Today was checked at 360, 390, 768, 1366 and 1440 CSS pixels, then in 800 × 360 landscape. A temporary Chrome profile used actual 200% page zoom on [Today](zoom-today.png), [Results](zoom-results.png), [Bank](zoom-bank.png) and [Account](zoom-account.png). The test checks document width, keyboard focus, Enter, Ctrl K, Escape, reduced motion and Hindi link names in the accessibility tree. A delayed response adds 200 synthetic buyer notes. Offline mode hides actions and reconnect restores the queue.

## Automated timings

At 360 × 800, the earlier Phase 06 run reached DEMO-240 from Today by keyboard in 0.47 s. UI-12 took 1.36 s alongside web checks and 0.61 s when repeated separately. Both versions included a screenshot. The runner and workload changed, so the observed difference needs a controlled repeat before drawing a performance conclusion. In the separate run, the first action appeared in 0.22 s and the three-row file reached preview in 0.34 s. Those measurements exclude human reading and decision time.

The owner joined a second business, saw an empty queue and switched back to the populated account. A simulated anonymous session returned the browser to sign-in. Component tests separately exercise expiry during a request and changes from another tab.

## Remaining risks

- **High impact if missed** — Keep S4–S8 service checks alongside the browser run. No live provider, staging, security or pilot approval follows from these fixtures.
- **Medium** — A spoken screen reader walkthrough and Hindi review with authorised operators remain open. No participant group was supplied. Test the four tasks in the [usability targets](../README.md#proposed-usability-targets) before drawing conclusions about speed or comprehension.
- **Low** — The legacy optional browser script still expects the old Invoice imports link. Use the scoped runner below. The previous task runner and screenshots remain untouched.

## Repeat locally

Use the existing local test cluster and Chrome. Run from the repository root in a fresh PowerShell session. The test creates a disposable database and writes synthetic screenshots in this directory.

```powershell
npm.cmd --prefix apps/web run build
Set-Location services/core
$env:PYTHONPATH = (Resolve-Path tests).Path
uv run --locked --with playwright==1.56.0 pytest -qs --tb=short ../../apps/web/browser_review.py
```
