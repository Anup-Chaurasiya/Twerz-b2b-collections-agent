# UI-01 · Today and invoice review · 28 December 2026

**Choose Focus for the owner.** At 360 × 780 the first two decisions fit without scrolling. Selecting Mehta Engineering replaces competing actions with one invoice and its payment history. Split keeps the buyer list available on desktop, useful for moving between cases, but wraps more names and repeats the selected row on mobile. This is a design judgment. Usability remains unverified.

[Open the local interactive preview](preview.html) · [Phase scope](../README.md) · [Research](../RESEARCH.md)

From `apps/web` run `node export-ui01.mjs` to regenerate the ignored offline copy. Alternatively run `npm.cmd run dev` and open `/ui01.html` on the local Vite server. The normal build still uses only index.html. The preview has no service calls, writes, storage or provider credentials. Remove the UI-01 entry, export script, src/ui01 and this evidence folder and revert the UI-01 status entry to roll back. No configuration or database changes.

## Try the comparison

1. In Today, open Kaveri Auto Parts. A delivery challan is missing. Contact stays paused. Close the invoice with × or Escape.
2. Review Mehta Engineering. The ₹30,000 verified allocation left ₹50,000 of ₹80,000 outstanding. Only ₹30,000 of the promised ₹50,000 arrived by 18 December, leaving ₹20,000 short. Never add those two balances. Open payment history for DEMO-R2.
3. Switch to Split with the invoice open. On narrow screens it expands under its row. Return to the list and open all six buyers. The three extra buyers stress the layout and are outside the reference cohort.
4. Use the Owner selector to try first visit, stale books, operator, viewer, Hindi labels, offline, denial, loading and retry. These are synthetic display states. They do not confer authority, import data or approve transactions.

| Journey | Desktop 1366 × 768 | Phone 360 × 780 |
| --- | --- | --- |
| Empty business | [Before](before-empty-desktop.png) / [First visit](first-desktop.png) | [Before](before-empty-phone.png) / [First visit](first-phone.png) |
| Busy Today | [Before](before-desktop.png) / [Focus](today-desktop.png) | [Before](before-phone.png) / [Focus](today-phone.png) |
| Existing invoice | [Top](before-invoice-desktop.png) / [History](before-history-desktop.png) | [Top](before-invoice-phone.png) / [History](before-history-phone.png) |
| Promise | [Focus](invoice-desktop.png) / [Split](split-desktop.png) | [Focus](invoice-phone.png) / [Split](split-phone.png) |
| Dispute | [Paused](dispute-desktop.png) | [Paused](dispute-phone.png) |

The [research](../RESEARCH.md) informed the short ranked queue (Growfin and Chaser), named assignee and hold reason (Peakflo), scannable buyer rows (CredFlow) and drill-down from amounts to evidence (Zoho). Preserve service order, even when the earlier concept led with the promise. The queue uses current shortfall. Only the detail uses the dated miss against the promise request ID. Treat the date, local time, buyer names and missing-document wording as fixture details. Today alone cannot supply a historical miss, specific proof status or portfolio summary.

## Local evidence

Headless Chrome with Playwright Core in a temporary ignored test folder loaded the existing Vite production build from disk via intercepted routes after loopback timed out. Session, worker, Today and DEMO-080 GETs were synthetic. Unknown API requests and writes were blocked. The separate offline preview used the same typed sample module. Baseline feature flags were off. The two runs used different delivery paths.

| Measurement | Existing desktop / phone | Focus desktop / phone |
| --- | --- | --- |
| Navigation to promise control visible in DOM | 152 / 132 ms | 137 / 49 ms |
| Automated click through scrolling the dated miss into view | 358 / 447 ms | 326 / 341 ms |
| Promise action top from page start | 728 / 811 px | 416 / 492 px |
| First decision top | See before captures | 313 / 352 px |

Single observations include browser automation overhead. Render values use navigation time through the first successful locator check. The second measurement starts at the promise click and includes automatic scrolling. These are not human task times or grounds for a performance budget. Existing initial build sizes are 0.40 kB HTML, 10.41 kB CSS and 377.76 kB JS, plus synthetic JSON of 2,894 bytes for Today and 1,542 for invoice detail, excluding session and worker. The standalone preview is 235,784 bytes including all samples and styles. No production performance claim.

Chrome checks covered 320, 360, 390, 683, 768, 920, 1366 and 1440 CSS pixels, both layouts, Escape and focus return, payment history, the dispute, role and recovery scenarios. The first two decisions use 44px targets. At 200% CSS zoom on desktop, initial overflow of 59px was fixed with container queries. Owner, operator, viewer and Hindi samples then fit. Native browser zoom, screen readers, complete Hindi copy, real operator comprehension and service latency remain unverified. No live sign-in, posting, dispatch, backend or database test. Retry changes only the simulated state. Browser Back and deep links remain production navigation work.

## Current handler and role inventory

Source review of `apps/web/src/main.tsx` and `src/features`. All means signed-in owner, operator and viewer with a selected business. Editors means owner and operator. These are visible UI paths, subject to feature flags, versions and server decisions. Shared error paths include retry, refresh or reload. This inventory does not assert server authorisation.

| Route and component | Handlers and role limits |
| --- | --- |
| / · Access | Anonymous session check, retry, managed sign-in, local user choice or disabled state. Authenticated invitation acceptance, business selection, tab change refresh, sign-out and route links. Owner creates operator or viewer invitations with retry. |
| /today and /buyers/:buyer · Today | All load, refetch on focus or timer, handle offline/online, switch English/Hindi, toggle priority/all, inspect buyer, bill, source and history, return. Editors refresh through Imports, snooze, assign and record internal notes. Viewers inspect only. |
| Today · UnmatchedCredits, Worker | All inspect unmatched entries. Editors prepare, review, edit and save manual credits. Owner inspects background summary, retries, pauses, resumes or requeues with reason and refreshes. |
| /imports and /imports/:batch · Books | All browse latest/older batches, retry, open confirmed report and invoice. Editors choose or change CSV, apply saved columns or map, verify preview, return to mapping and confirm with replay key. |
| /invoices/:invoice · Books | All read current and reported amounts, compare dates, open batch history and refresh. Editors keep recorded data. Owner confirms eligible opening correction before later activity. |
| Invoice · Collections | All inspect linked history, blockers, prior misses and reversals. Editors record promises, claims, holds, uncertain matches and prepared receipts. Owner loads draft, confirms bank time, verifies allocations including splits/excess, resolves or rejects, adjusts TDS, fee, credit note, discount, write-off or debit note, and links reversal. Review, edit, confirm or reload on error. |
| Invoice · Issues | All inspect timeline. Editors open invoice or buyer hold, assign, scan and attach proof or corrections, request private ticket/read, inspect local OCR and scan history, prepare preview and acknowledge. Owner releases eligible hold with resolution. |
| Invoice · Review | Editors log replies with pause, select manual or enabled local suggestions, correct and record promise, claim, opt-out or scoped issue, preview wording in English, Hindi or Hinglish and refresh. |
| Invoice · Mail | Owner with simulation enabled refreshes thread, changes policy, grants/revokes balance and document permission, records opt-out, previews language and attachment, approves, queues, cancels before start, dispatches/reconciles simulation, logs private note or simulated reply. |
| /bank and /bank/:source · Bank | Editors open queue, choose account link and source, preview statement, inspect source and credit rows, use as-of date, reset to today and retry. Owner confirms import, selects current match, verifies receipt via Collections or releases unrelated hold with reason. Viewer links hidden. Direct URL must still rely on server denial. |
| /results · Results | Enabled owner refreshes report, confirms opening or pilot enrolment, downloads pilot summary, requests case export and downloads ready ZIP. Disabled or non-owner deep links can render an empty body. |
| /status · main | Standalone API and PostgreSQL checks, 15-second polling and manual refresh without business selection. |

UI-01 stops here. Review the desktop and phone evidence before authorising UI-02.
