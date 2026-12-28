# UI-04 · Invoice import and repair

28 December 2026. Chrome screenshots use the production web build with synthetic API responses. Phone captures show the visible step. Some earlier captures include the full scrollable page.

| Task | Desktop, 1366 px | Phone, 360 px |
| --- | --- | --- |
| Prepare CSV | [Before](before-upload-1366.png) / [Focus](upload-1366.png) | [Before](before-upload-360.png) / [Focus](upload-360.png) |
| Match columns | [Before](before-mapping-1366.png) / [Focus](mapping-1366.png) | [Before](before-mapping-360.png) / [Focus](mapping-360.png) |
| Locate an error | [Row 3](repair-1366.png) | [Row 3](repair-360.png) |
| Check totals | [Before](before-review-1366.png) / [Focus](review-1366.png) | [Before](before-review-360.png) / [Focus](review-360.png) |
| Filter flags and duplicates | [Desktop](changes-1366.png) | [Phone](changes-360.png) |
| Open a confirmed invoice | [Before](before-confirmed-1366.png) / [Focus](confirmed-1366.png) | [Before](before-confirmed-360.png) / [Focus](confirmed-360.png) |
| View history | [Viewer](history-1366.png) | [Viewer](history-360.png) |

## Walkthrough

1. In a synthetic workspace, open Imports as an operator. Download the header or select the [three sample invoices](../../../Twerz-Start/fixtures/invoices.csv). Check each field against its source column. A saved mapping can be changed.
2. Try an invalid date in row 3 of a copy. Check the row message, correct the source CSV and choose Change file. The service returns row numbers and safe reasons. The application keeps drafts in memory.
3. Preview the clean file. Verify both totals are ₹3,50,000 before confirming. Expand a confirmed row to open the invoice. Import the same file again and check the tracked total stays ₹3,50,000.
4. For the comparison example, lower DEMO-080 to ₹70,000, repeat DEMO-240 and omit DEMO-030. Filter the flagged and duplicate rows. The file total falls to ₹3,10,000 while the recorded total stays ₹3,50,000. A missing invoice remains outstanding.
5. If confirmation loses its response, choose Check batch. If the service cannot confirm the outcome, retry the same confirmation while the preview is open. After a stale response, return to mapping and preview fresh books. Viewers can inspect confirmed history only.

## Verification

Run from the app root with the existing Python environment on PATH.

```powershell
python -B -m unittest discover -s Twerz-Start/reference -v
python -B Twerz-Start/reference/case.py
npm.cmd --prefix apps/web run typecheck
npm.cmd --prefix apps/web run lint
npm.cmd --prefix apps/web test
npm.cmd --prefix apps/web run build
Push-Location services/core
./.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -qx --tb=line tests/test_imports.py
Pop-Location
```

All checks passed. The 10 reference tests and case produced the expected results. The 53 web tests include role restrictions, invalid mappings, offline and stale requests, confirmation recovery and filtered totals. Five existing PostgreSQL tests exercised an isolated temporary database, including replay, access isolation, races and rollback.

Chrome exercised the import steps at 360, 390, 768, 1366 and 1440 CSS pixels and with 200% CSS zoom. Checked keyboard expansion, row errors, comparison filters, the viewer history link and Back. Browser responses were simulated separately from database tests. Native zoom, screen readers, human usability and a browser connected to the live service remain unverified.

## Rollback

Restore the preceding web build, or undo only UI-04 edits in Books.tsx and Books.test.tsx and remove imports.css. Preserve the earlier Focus changes in the working tree. No configuration, migration, contract or dependency changes are required.
