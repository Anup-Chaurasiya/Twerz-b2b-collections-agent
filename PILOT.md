# Five-owner pilot | founder worksheet

**Local rehearsal only.** Staging and the live pilot remain on hold. Use fictional data. This workflow sends no messages and charges no one. The founder must obtain release clearance and business authority before any live enrolment. Keep completed sheets, supporting records and the ID mapping in separate approved private storage outside Git, logs, AI tools and CI. An aggregate export still contains sensitive amounts.

## Inspect a synthetic report

Run in PowerShell at the repository root with the local Python 3.12 environment. This creates a new temporary synthetic worksheet. The report prints to the terminal.

```powershell
Set-Location services/core
$sheet = Join-Path $env:TEMP ("pilot-" + [guid]::NewGuid() + ".json")
.venv/Scripts/python.exe -B -m twerz.pilot_review --worksheet tests/fixtures/pilot-example.json | Set-Content -Encoding ascii $sheet
.venv/Scripts/python.exe -B -m twerz.pilot_review $sheet
```

Expect 20.00% recovery, two of four invoices paid, day 9 to reach halfway, four active weeks and a missing baseline. To try the comparison, replace the worksheet's `prior: null` value with this JSON object and rerun the last command.

```json
{
  "start_offset": -30,
  "matched": true,
  "match_basis": "similar_age_buyer_dispute",
  "opening_paise": 100000000,
  "recovered_paise": 17000000,
  "invoices": 4,
  "paid": 2,
  "halfway_day": 18
}
```

Expect 17.00% previously and +3.00 percentage points. Receiving ₹2 lakh on ₹10 lakh does not establish that the product generated ₹2 lakh. One owner cannot establish the group decision.

## Day 1 · onboarding call

1. Confirm authority, approved participants, scope, support contact, exit and deletion arrangements. Explain that every bank match needs human approval. Ask the owner to describe one delayed invoice and show how staff normally resolve it. Agree how to record time and errors.
2. Before viewing outcomes, select a prior 30-day period under usual follow-up. Use its start date minus the pilot start date in days for `start_offset` (at most −30). Compare similar buyer mix, invoice ages and disputes using approved records. Apply the same opening, cash and timing rules to both periods. Preserve the matching rationale privately. If dissimilar, use `matched: false` and `match_basis: "unmatched"`. With no evidence leave `prior` null.
3. Reconcile fresh books as owner. In **Today → Results → 30-day pilot**, check the overdue total and confirm once. The server records the instant, revision, opening principal, buyer, age and dispute state. The existing Results opening stays intact. A retry cannot replace the pilot opening. Record the date privately. Refresh stale books or changed balances before retrying.
4. Download the pilot summary there. Each business has a random alias. Keep only the approved aggregate, never the case ZIP. Use the worksheet command above with the exported JSON in place of the fixture. Use one sheet per business. Keep dated versions and link corrections to the prior sheet privately. When refreshing, replace only the summary from the same alias. The tool validates fields but cannot authenticate edited offline evidence.

## Weekly check-in

Ask which invoice moved, who did the work, which step failed and whether a buyer could have received an incorrect demand. Stop an affected workflow immediately for serious harm. Record even unsuccessful attempts. Use these columns for each alias and reconcile totals with the worksheet.

| Days | Useful owner or staff work | Owner min | Founder min | Automated tasks | Corrections | Incorrect demands | Failure category and count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1–7 | | | | | | | |
| 8–14 | | | | | | | |
| 15–21 | | | | | | | |
| 22–28 | | | | | | | |
| 29–30 | | | | | | | |

Use the four full weeks for retention. Report the last two days separately. Recorded promises, receipt approvals, resolutions, rejections, opening issues, attaching proof, acknowledgements and releases can qualify. Automated tasks and founder assistance alone never count. Use separate authorised accounts and never have a founder operate a participant's login.

Enter cumulative `owner_minutes`, `founder_minutes`, `automated_tasks`, `corrections`, `incorrect_demands` and `serious_harm` (true or false). For `failures`, use counts such as `{"import": 2, "review": 1}`. Other categories are matching, access, documents, price and other. Use {} for confirmed none. Do not double count issues already in the export. Record missing observations as null. The report shows all tied leading obstacles.

## Day 21 · owner question

“Would you pay ₹1,499 for the next 30 days? What would you need to change before deciding?”

Record `day21` as yes, no or unsure. Keep the explanation private. This answer cannot establish payment.

## Day 30 · close and review

- After the 30th India calendar date closes, refresh books and download the final summary. Day 1 is the enrolment date. Check approved bank allocations by value date, capped per opening invoice. Exclude earlier postings, excess, interest, TDS, credits, write-offs and reversed allocations. Re-export after corrections, including later reversals. New invoice receipts appear separately in `later_paise`. Previously existing invoices that were not overdue stay outside both groups.
- Read paid, partial and unpaid counts alongside recovery. Compare the first day at least half the invoices reached full opening principal. Round the required count up. Leave `halfway_day` null if unreached. Both periods must reach it for a speed comparison. A tie is not faster. Review median hours from issue opening to release, including carried-in issues, unresolved counts, owner minutes per resolution, weekly retention, assistance, failures and wrong demands.
- Verify the month-two payment privately by close. Enter net settled paise in `verified_month_two_paise`, zero for confirmed nonpayment or null when unchecked. Count at least 149900 paise once per business. Exclude promises and refunds. Enter actual support, model and acquisition costs in the three corresponding paise fields, allocating shared costs once. Each category totals all participating businesses' costs divided by observed payers, rounded to the nearest paise. Missing costs or unknown or zero payer denominators yield null.
- From services/core run `.venv/Scripts/python.exe -B -m twerz.pilot_review A.json B.json C.json D.json E.json` with the five private worksheet paths. Review each owner and the aggregate. Report raw comparisons, assistance and uncertainty. Do not claim causality.
- Serious harm overrides all other decisions. For five complete observations, continue with at least three payers, four weekly businesses and three credible speed improvements. With two payers fix the most frequent obstacle. With zero or one revisit the segment. Otherwise report **insufficient evidence**.

## Schema and rollback

No new dependencies, provider settings or background jobs. From services/core on a disposable local database use `.venv/Scripts/python.exe -m alembic upgrade head`. Migration 0016 follows 0015 and adds an owner-only table with the audit and outbox trigger chain. Roll back the app first. On an empty pilot table use `.venv/Scripts/python.exe -m alembic downgrade 0015`. A populated table blocks downgrade. Retain it and correct forward.
