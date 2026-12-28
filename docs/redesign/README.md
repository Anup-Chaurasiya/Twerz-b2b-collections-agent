# VasooliGuard by Twerz · Frontend redesign

[Competitor research](RESEARCH.md) · [Open the standalone concept](index.html) · [Product stories](../PRODUCT.md) · [Current status](../STATUS.md)

**Decision proposed** — Open the signed-in product on the work the business needs to finish. A returning owner should immediately see the first decision, the amount at stake and what was last checked. A new owner should reach a verified opening balance without a founder explaining the interface. Accounts staff need a fast, repeatable route from a spreadsheet to a checked invoice.

This is the UI programme. It leaves the product roadmap at Phase 16. UI-00 covers research and a disposable prototype. UI-01 through UI-12 are separate implementation and review cycles. Each can span multiple sessions. No hosted release, real enrolment or live communication is part of this work.

## Current visual review

Open the [five-screen preview](merchant-review.html) to compare first visit, priorities, import, account and sign-in. Only the preview tabs are interactive. This version uses the landing page palette and typefaces. Earlier phase screenshots and prototypes document previous designs.

## Try the original prototype

Open index.html directly in a browser. It is self-contained, with no external requests, persistence or access to the app. The fictional names, assignments and timestamps illustrate a possible owner view on 21 December. Amounts follow the [three-invoice example](../../Twerz-Start/fixtures/README.md) after the approved allocations, before the reversal.

1. Choose **Preview first visit** and **Try a sample import**. Verify the ₹3,50,000 opening amount. Return to the sample workspace.
2. Choose **Review promise**. Explain why ₹20,000 was missed but ₹50,000 is still open.
3. Find **030** in Buyers. See why contact is paused. Visit Bank and explain why the unidentified ₹30,000 is still there.
4. Compare Results with Today. ₹1,30,000 verified plus ₹2,20,000 still open accounts for the original ₹3,50,000 in this example.

This sketches five destinations and a first visit. It omits login, real file handling, edits, administrative tools and most error states. Its fixed figures and inline code belong only in this document. Build the app in React against typed responses. Never ship this file as an application route or seed customer accounts from it.

## What is being replaced

The running app at port 5173 is [apps/web](../../apps/web/src/main.tsx). The separate frontend folder, marketing site and backend stay untouched. The five observed signed-in screens showed an empty demo business. Populated workflows below come from source and tests, pending hands-on verification.

| Route today | Diagnosis and destination | Phases |
| --- | --- | --- |
| / | Access.tsx combines sign-in, invitations, switching, navigation and team setup inside a 29rem form. Split session states from daily work. Preserve invitation entry, sign-out and business choice. | 01–03, 11 |
| /today | Today.tsx has a 45rem layout, its own header, priority rows, all buyers, manual credits and worker controls. Put decisions first, preserve access to exceptions and move operations to owner tools. | 02, 05, 06, 09, 11 |
| /buyers/:buyer | Shares Today and filters the returned buyers. Add an explicit list, selected buyer context and invoice navigation. | 05–06 |
| /imports and /imports/:batch | Books.tsx uses a 51rem layout. Expose preparation, mapping, verification, confirmed history and recovery as steps. | 04 |
| /invoices/:invoice | Books.tsx stacks mail, reply interpretation, issues, collections, source differences and history. Make each reachable from one persistent case header. | 06–08 |
| /bank and /bank/:source | Bank.tsx handles credits, upload, file preview, confirmed sources and matching. Preserve links between source, decision and receipt. | 09 |
| /results | Results.tsx combines three different jobs. Separate financial reporting, private exports and pilot controls. Give unavailable deep links a clear outcome. | 10–11 |
| /status | main.tsx renders a separate health page. Retain standalone recovery and diagnostic information when a session cannot load. | 02, 11 |

## Navigation and visual direction

- **Desktop** — One stable left rail with Today, Buyers, Invoices, Bank and Results, filtered by permission and availability. Header carries current business, role, language and account menu. Put imports and history under Invoices with an Import shortcut on Today. Team, invitations, switching and sign-out stay reachable from the account menu. No dead destinations.
- **Phone** — Prioritise the queue above the fold. Use compact navigation with overflow for secondary tools. A selection opens a focused full-width detail view with a clear return to the same row. Keep amounts intact, allow Hindi labels to wrap and avoid sideways page scrolling. The concept's stacked detail is a starting point to improve in UI-01.
- **Visual identity** — Proposed evergreen rail #102F2D, warm grey canvas #F6F8F7, white working surfaces, ink #162B2B and action green #006A53. Use amber for review, red for blocking errors, always with words. Test contrast before locking tokens. Use a 4px spacing scale, 8px controls, 12–14px groups, 14–16px body and 26–32px titles. One consistent icon family, aligned tabular Indian currency, natural Hindi fallback, local fonts. Let data and actions dominate.
- **Interaction** — Maintain list position and filters through detail and Back within a business. Clear them on session change. Show selection, field-level correction, save progress and an explicit result. Prefer short transitions for detail and focus, respecting reduced motion. Separate everyday actions from exceptions. One primary decision per context.
- **Language** — Replace “worker” with “Background tasks” in the owner menu. Say “Payment reported · check bank” for a claim. Use “Still owed” and “Short on 18 Dec” on separate lines. Label simulated email throughout. Ask a Hindi-speaking operator to review core wording before release.

## Implementation sequence

### UI-01 · Establish the baseline and prove the design

Inventory every handler and role in the files above. Capture the current journey using local synthetic data only. Include a fresh business, a busy list with long names and a disputed payment. Measure route payload, render time and first task completion before setting budgets. Build isolated typed stories for Today and one invoice on phone and desktop. Compare a focused list with a list and adjacent detail using the same story. Include first visit, stale data and an operator view. Pick one direction and record why.

**Pass when** the first action is visible at 360×780 and 1366×768, the selected invoice and next step are unambiguous, and the two shortfall figures are easy to explain. Show screenshots and open issues before changing all routes. If real reviewers are absent, label usability unverified.

### UI-02 · Design system and application frame

Create shared tokens, typography, icons, amount/date components, navigation, page headings, rows, form fields, alert/status regions, dialogs, loading placeholders and recovery views. Replace per-page header and CSS width overrides incrementally. Keep short forms narrow inside the larger workspace. Wire existing destinations first and add new ones only as they ship. Cover missing routes, unavailable features and connection failure.

**Pass when** each existing URL survives refresh, keyboard traversal and Back. Verify active location, focus return, zoom, disabled permissions and no duplicated header. Old screens remain usable inside the frame.

### UI-03 · Access and first session

Redesign session checking, managed login, local test login, disabled login, retry, no membership, invitation acceptance, multi-business selection and logout. Respect incoming links after authentication and recheck the selected business. Route an authorised returning owner to Today. Show onboarding only after a successful empty response. Offer the actual import path, required columns and an optional isolated sample walkthrough. Give viewers a read-only explanation.

**Pass when** S1 covers sign-in, expired access, invitation errors, switching with two tabs, direct links and sign-out. No last-business flash, test selector in managed mode or invitation form as the default home. The path works before the full import redesign.

### UI-04 · Invoice import and repair

Build a guided CSV path from file requirements and an exact sample header to column mapping, preview, resolution and confirmation. Explain the existing UTF-8, 1 MiB, 1,000-row and single-company/date constraints in plain language. Preserve saved mapping behaviour. Show missing fields, duplicate rows, source line, old/new values and totals. Keep batch history and a link to the imported invoice. Make retry and ambiguous submission outcomes visible.

**Pass when** S2 imports the example, shows ₹3,50,000 before confirmation, locates an invalid row and replays without duplicate balances. A viewer cannot upload. A missing invoice is never presented as paid.

### UI-05 · Today and owner decisions

Build the real default home. Give new users a concrete path to opening balances. Distinguish no invoices, nothing due, waiting for a summary, stale books, conflicting files, a failed request and offline use. Keep server-ranked buyer groups and show up to three priorities. Present reason, amount, assignee, source, checked time, hold and one appropriate action. Preserve snooze, assignment, internal notes, English/Hindi controls and unmatched credits. Only display summary figures with a matching scope and timestamp.

**Pass when** S3 works on a phone and desktop. A fresh owner reaches a priority from login without visiting Account. A stale owner sees the refresh path. Test a concurrent change, a retry and a role downgrade. Avoid fetching full Results on every visit merely to fill the header.

### UI-06 · Buyers, invoices and case navigation

Build searchable Buyers and Invoices views using authorised data already received. Label scope, show filtered counts and preserve selection. Support buyer and invoice lookup, due order and source conflicts where available. Provide buyer history, open bills, assignee, call notes and existing activity. Open an invoice with a persistent buyer, open amount, due date, source and hold summary. Group payment history, proof, replies and import sources. Preserve comparison, keep-recorded decision and permitted opening correction.

**Pass when** searching DEMO-080 reaches the right buyer and invoice and Back restores the list. Test duplicate display names, unknown IDs, empty filters, a missing source and loss of access. Avoid requesting each invoice to populate a table.

### UI-07 · Promises, claims and cash decisions

Replace the long action selector with contextual paths to promise, reported payment, hold, uncertain match, prepared receipt, owner verification, bank time, resolution, rejection, adjustment and linked reversal. Show the target record, evidence, reason and cash effect before confirmation. Preserve every supported adjustment type. Explain what is still open, what was missed at the due date and what is currently unfulfilled. Distinguish operator preparation from owner approval.

**Pass when** S4–S5 cover ₹2,40,000 unchanged on a claim, ₹1,40,000 after allocation, and ₹20,000 missed against ₹50,000 open on the other invoice. Later payment preserves the historical miss. Test double submit, timeouts, stale versions, reversal and denied actions.

### UI-08 · Documents, disputes and reply review

Give Issues, Review and Mail separate sections under the invoice. Include issue assignment, evidence timeline, upload, scan state, original and corrected proof versions, restricted downloads, OCR suggestions, acknowledgement and closure. Place the original reply beside the proposed finding, manual alternative and decision. Preserve stop and hold rules. Separate simulated thread, local inbox, wording preview and owner review. Keep unavailable AI and mail surfaces gated.

**Pass when** S6 handles the missing challan with ₹30,000 still owed. Test unreadable proof, expired tickets, a conflicting suggestion, provider off, held buyer and simulated delivery failure. No real send, automatic posting or inferred consent.

### UI-09 · Bank reconciliation

Guide users through source selection, file validation, duplicates and confirmation. Separate manual unmatched entries from bank imports. Offer a credit list and side-by-side review on desktop, a stepped review on mobile. Show source row, payer evidence, selected invoices, remaining credit, proposed allocation and approval status. Keep unrelated-transfer release, excess, reversal history, as-of view and owner-only actions available.

**Pass when** S7 imports the duplicate once, leaves the unrelated ₹30,000 unallocated, exposes who may approve and never restores a reversed receipt on replay. Test split allocations, navigation away and back, date changes, failed requests and changed invoice versions.

### UI-10 · Results, evidence and pilot review

Build an owner-only report with clear time windows, source freshness, net verified principal, held amounts and exclusions. Connect totals to contributing records where traceable. Separate weekly activity from the frozen opening group. Show private export preparation, failure, expiry and one-use download. Separate irreversible opening confirmation from authorised pilot enrolment and pseudonymous download.

**Pass when** S8 reconciles ₹1,60,000 unique credits, ₹1,30,000 allocated, ₹30,000 unmatched and ₹2,20,000 open. Missing history stays unknown. Stale totals stay hidden. Test a disabled feature, an expired package and revoked access.

### UI-11 · Team, operations and service health

Finish account, invitation creation and recovery, role explanations, business switching and language access. Put the daily summary near the work and pause, resume, failure details and requeue under owner operations. Retain required reasons. Make service health usable during a partial outage with visible last-check state and retry. Preserve direct /status access without exposing business data.

**Pass when** viewers and operators cannot reach owner controls even by URL. Verify invitation replay, job failure, reason validation, pending summary and recovery. Revisit the route inventory and confirm every original action still has a home.

### UI-12 · End-to-end quality and usability review

Exercise S1–S8 with synthetic fixtures and existing service contracts. Compare old and new screenshots and task measurements. Test fresh and populated accounts, long histories, Hindi wrapping, device rotation, keyboard, screen reader, zoom, motion preference, slow networks, stale sessions and tenant transitions. Record remaining risks by severity. Run a private usability walkthrough if authorised participants are available.

**Pass when** no known critical loss of access, unsafe contact, misleading money, duplicate mutation or inaccessible core journey remains. Require dated evidence for tested paths. A frontend pass cannot clear staging, security, backend or pilot gates.

## How to run each phase

Copy this prompt and replace UI-01 with the next phase after reviewing its predecessor.

> Read AGENTS.md, Twerz-Start/START-HERE.md, docs/STATUS.md, docs/PRODUCT.md, docs/DECISIONS.md and docs/redesign/README.md. Execute only UI-01 from the redesign plan. Read the referenced original phase guidance for the affected workflow. Preserve existing work. Work in apps/web and scoped UI documentation only. Keep the backend, generated contract, landing site, credentials and real data untouched. Reproduce the current flow, implement the specified scope, test roles, failure states and responsive layouts, inspect the result visually and record evidence and gaps in docs/STATUS.md. Show before/after evidence using synthetic data, give a short walkthrough and stop. No deployment, paid services, messaging or later phases.

### Delivery rules for every phase

- Use existing React, TypeScript, Vite, React Router, TanStack Query and generated API types. Start with CSS tokens and native controls. Consider Lucide for consistent icons, Radix primitives for complex overlays and TanStack Table only where sorting and selection justify it. Check compatibility, licence, keyboard support and bundle cost. Lock adopted dependencies with npm. No paid UI service is required.
- Source permissions from the current session and enforce existing server decisions. Preserve CSRF, request IDs, version checks and business-scoped invalidation. Clear sensitive data on switch and logout. Keep drafts in memory only within the authorised context. Do not persist financial data in URLs, analytics or browser storage. Never queue money changes offline.
- The schema exposes Today, invoice detail, import batches, bank, worker and Results with different scopes. There is no general global search endpoint in the current schema. Verify list completeness before promising all historical invoices. Gate Results, local suggestions and simulated mail on the existing flags. When a figure cannot be supported, omit it or explain why. Record API gaps for later without changing services.
- The concept assumes an owner with reporting enabled and fresh, compatible data. A production home must verify the scope of every total. Prefer links to authorised reports over duplicating expensive calls. Avoid summing money in JavaScript floating point or inferring a policy from dates. Keep integer paise and Asia/Kolkata semantics.
- Check at 360, 390, 768, 1366 and 1440 CSS pixels, including short laptop screens. Require readable contrast, clear focus, labelled controls, text equivalents for charts, 44px touch targets for primary actions, 200% zoom and usable errors. Test owner, operator and viewer, feature off, loading, empty, success, retry, offline, conflict and denial where relevant.
- Run the two root reference commands in AGENTS.md and the web commands below. Add focused component tests, browser checks and existing integration scenarios appropriate to the phase. Use only synthetic services for writes. Record anything unavailable. Keep changes small enough to restore the previous frontend build independently. No schema migrations.

```powershell
npm.cmd --prefix apps/web run typecheck
npm.cmd --prefix apps/web run lint
npm.cmd --prefix apps/web test
npm.cmd --prefix apps/web run build
```

### Proposed usability targets

Use these as goals to test, not claimed outcomes. Start with two design partners, then repeat with five authorised participants using fictional data. Keep completed observation notes outside Git.

| Task | Proposed acceptance |
| --- | --- |
| Returning owner finds the first issue and explains the next action | At least 4 of 5 within 15 seconds without coaching |
| Accounts maps and checks the clean three-row file | At least 4 of 5 within three minutes without coaching |
| Find an invoice and explain the promise versus balance | At least 4 of 5 find it within 30 seconds, no one mistakes a claim for cash |
| Decide what to do with the unidentified credit and disputed invoice | Zero mistaken approvals or unsafe contact choices |

Defer live Tally sync, external messaging, new global APIs, subscriptions, forecasting and legal workflows to separately authorised product work. Never display a simulated integration as connected.
