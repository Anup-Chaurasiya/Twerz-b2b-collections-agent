# UI-02 · Focus workspace review

28 December 2026. These screenshots show the local React production build with synthetic responses. Chrome loaded the build from disk through Playwright request interception. The browser blocked writes and external requests.

| Screen | Desktop 1366 × 768 | Phone 360 × 780 |
| --- | --- | --- |
| Today | [Before](before-today-desktop.png) / [Focus](today-desktop.png) | [Before](before-today-phone.png) / [Focus](today-phone.png) |
| DEMO-080 | [Before](before-invoice-desktop.png) / [Focus](invoice-desktop.png) | [Before](before-invoice-phone.png) / [Focus](invoice-phone.png) |
| Hindi actions | [Desktop](hindi-desktop.png) | [Phone](hindi-phone.png) |

## Walkthrough

1. Open Today. The queue keeps the server order. The two leading actions fit above the phone navigation bar. Review shortfall opens DEMO-080. The buyer still owes ₹50,000, of which ₹20,000 is the current promise shortfall.
2. Use Back. Focus returns to the original link. Expand the list, open the last buyer history and return. The expanded list stays open within the same session.
3. On a phone, open More for Account, Status and eligible Results. Escape returns focus to More. Viewers have no Bank destination. Buyer history belongs to Today and invoices sit under Imports until separate lists ship.

## Verification

Run from the repository root with the local virtual environment on PATH.

~~~powershell
python -B -m unittest discover -s Twerz-Start/reference -v
python -B Twerz-Start/reference/case.py
npm.cmd --prefix apps/web run typecheck
npm.cmd --prefix apps/web run lint
npm.cmd --prefix apps/web test
npm.cmd --prefix apps/web run build
~~~

The local browser harness ran from apps/web with node node_modules/ui01-check/frame.mjs in the existing ignored Playwright Core installation. It uses the UI-01 sample and empty reports for secondary screens. It is local test tooling and is absent from fresh checkouts.

- Today, invoice, expanded list, focus return and Hindi action labels passed at 360, 390, 768, 1366 and 1440 CSS pixels. Mobile Escape returned focus to More.
- Direct loads, refresh, Tab and Back smoke checks covered account, Today, buyer, imports, batch, invoice, Bank, source, Results, standalone status and an unknown URL at 360 and 1366. The [200% CSS zoom check](zoom.png) caught overlapping columns. Container queries fixed them. No horizontal page overflow appeared on the repeat run.
- Chrome checked owner, operator and viewer navigation, blocked Results, a failed Today request, Retry and offline recovery. Component tests cover disabled Results and viewer Bank URLs without protected requests.
- Native browser zoom, screen readers, a full keyboard audit, human usability, Hindi translation review, live services and database integration remain unverified.

## Rollback

Restore the previous apps/web build or reverse only the UI-02 edits to main.tsx, Access, Books, Today, Worker, their affected tests and styles. Remove the new Frame component, its tests and frame.css together. Preserve UI-01. No dependency, configuration, API or database changes are required.
