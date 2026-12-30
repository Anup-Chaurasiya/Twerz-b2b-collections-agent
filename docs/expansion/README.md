# Phase 6 · Automation and expansion

**Start with [E00](E00.md). All eight capabilities are planned. None is cleared for sale by this plan.** This is the business roadmap called Phase 6. The original engineering phase 06 was the mobile Today screen. Keep those IDs and migration numbers separate.

The product test for an owner-run component supplier is simple. When a buyer says “I paid”, can accounts stop the next reminder, find the evidence and tell the owner exactly what is still due? Measure how much work this takes, how often the decision is wrong and whether the owner pays to keep using it.

## Start here

Paste this from the application root. It makes a readiness assessment and updates only the local status log.

```text
Read docs/expansion/README.md, RUN.md and E00.md in that folder. Execute only E00 under AGENTS.md. Inspect the current worktree and pilot evidence. Update only docs/STATUS.md. Give me the first unmet condition and one next action. No implementation, push, deployment, external delivery, charges or live data.
```

After E00, use the linked briefs below. Each code block starts **one** task in a new Codex session. Read the entry condition, paste A, [review it](RUN.md#review-one-step), [fix failures](RUN.md#fix-one-step), then paste B and repeat. [Verify the actual integration](RUN.md#verify-one-real-integration) when applicable and run the [release review](RUN.md#release-review-for-one-capability) after **each** capability. A successful local build never enables a provider. A blocked optional feature can be skipped.

## Where work starts

The local application already covers invoice imports, Today, promises, claims, disputes, bank matching, owner approvals and pilot measurement. Preserve these flows. The [current status](../STATUS.md) records local AI review, a simulated inbox and manual renewal requests. Hosted identity verification, recovery and customer pilot evidence were still outstanding when this plan was written. The [first-pilot guide](../FIRST-PILOT.md) covers those prerequisites.

Use these prompts in this application workspace. Several original planning documents and the status log are locally excluded from Git. A fresh checkout may lack them. Keep the reviewed planning kit available privately and never commit completed discovery worksheets.

## Recommended order

This is a priority proposal. Move a feature forward when the pilot shows a repeated cost and its dependencies are ready. The letters are separate changes. Each row names the evidence to bring back to the owner.

| Brief | Build in order | Start when | Measure against current practice |
| --- | --- | --- | --- |
| [E00 · Core check](E00.md) | Assess use, payment, release evidence and the biggest obstacle | Now | One decision and one next action |
| [E01 · Common controls](E01.md) | A. Decision rules → B. Safe jobs and emergency stop | Core pilot supports expansion and a first use case is selected | Every blocked action has a reason, no duplicate effects under retry |
| [E02 · TallyPrime](E02.md) | A. Pair one company → B. Import changes → C. Recover and reconcile | Repeated exports delay work | Minutes per refresh, stale days and unexplained differences |
| [E03 · AI suggestions](E03.md) | A. Rules baseline → B. Cited suggestions → C. Blind evaluation | Owners spend time reconstructing cases | Time to a correct decision, correction rate and cost |
| [E04 · Automated email](E04.md) | A. Schedule in shadow → B. Connect one provider → C. Restrict automatic sending | Permitted routine emails repeat | Minutes per eligible follow-up, incorrect demands, complaints |
| [E05 · WhatsApp](E05.md) | A. Eligibility decision → B. Enforce it → C. Permitted integration only | Assess policy early. Keep restricted collection off | Policy denials, wrong contacts, successful handoffs |
| [E06 · Buyer self-service](E06.md) | A. Verify access → B. Share statement → C. Resolve issues | Repeated statement or document requests | Time to acknowledgement, unresolved requests, staff touches |
| [E07 · Payment links](E07.md) | A. Bind an order → B. Verify events → C. Reconcile to bank | E06 and approved merchant flow, repeated payment friction | Time to verified allocation, unreconciled money, duplicates |
| [E08 · Subscriptions](E08.md) | A. Define access → B. Collect renewals → C. Recover billing failures | Settled manual renewals and repeated admin work | Net renewals, support cost, incorrect grants or lockouts |
| [E09 · Forecasting](E09.md) | A. Reconstruct past views → B. Backtest → C. Explain the range | Sufficient verified history and a weekly planning decision | Forecast error, bias, interval coverage, owner use |

**Dependencies.** E01 is the shared engineering entry point. E02, E03, E04, E06, E08 and E09 can proceed independently after it. Reliable CSV and bank refreshes can support them without Tally. E04 works with AI off. E05A may run as research at any time. E05B needs E01. E05C also needs affirmative permission for its precise use. E06 can use a separately verified invitation route. E07 uses E06 so we can check access and amount immediately before checkout. E08 bills the business for Twerz and has no dependency on buyer payments. E09 can start collecting dated observations early under an approved retention policy.

**Scope.** Keep voice, statutory assistance (original phase 20), autonomous negotiation, write-back to Tally, lending decisions, legal filings, a public demo and marketing changes outside this plan. This plan splits the original phases [17](../../Twerz-Start/phases/17.md), [18](../../Twerz-Start/phases/18.md), [19](../../Twerz-Start/phases/19.md) and [21](../../Twerz-Start/phases/21.md) into narrower tasks. Those are background reading. Do not run their combined prompts alongside these.

## What to learn from Halegrow

The [project comparison](../redesign/HALEGROW-REVIEW.md) identifies the competitor as Halegrow. The observations below come from public pages checked on 29 December 2026. No private product, customer outcomes, pricing conversion or reliability was tested.

| Public positioning | Twerz decision to test |
| --- | --- |
| [Halegrow features](https://halegrow.com/features) describe Tally-based follow-up, promise checks and reviewed receipt entry. | Start read-only. Show the owner the age of both books and bank evidence and explain every difference. |
| [Features](https://halegrow.com/features) describe automatic email and owner-initiated WhatsApp. [Pricing](https://halegrow.com/pricing) describes automatic WhatsApp as upcoming. | Make “why we paused” visible on every invoice. Test narrowly authorised email first. Never infer permission from another product's marketing. |
| [Buyer pages and payment options](https://halegrow.com/features) include statements and direct payment. | Give buyers one way to flag a wrong amount, acknowledge a challan or report a transfer. Track each through staff review. |
| [Reports](https://halegrow.com/features) include buyer ratings, cash flow and an assistant. | Show a cited next action, the uncertainty and a weekly range with past errors. Measure how often owners correct the answer. |
| [Pricing](https://halegrow.com/pricing) lists a ₹999 monthly Start tier. | Test the existing ₹1,499 assisted month-two offer. Compare the fee with measured time saved, direct costs and paid retention. A listed price tells us little about willingness to pay. |

[WhatsApp Business Messaging Policy `4](https://business.whatsapp.com/policy) lists debt collection as restricted. Treat that as a product constraint from day one. [E05](E05.md) explains what to do if no eligible use exists.

## How to decide what earns a place

1. **Find the bottleneck.** With permission, use the existing [five-bill discovery worksheet](../DISCOVERY.md). Record each delay, its frequency, staff minutes, errors and the next decision. Keep completed observations outside this repository and AI tools. Ask the owner what they would pay to remove one repeated task.
2. **Choose one bet.** Prioritise a workflow repeated across paying businesses that consumes the most avoidable time or causes serious errors. Fix serious safety issues before expansion. If imports are fast but document requests dominate, choose E06 first. If the only problem is missing permissions, fix the process first.
3. **Write down success before building.** Define the eligible cases, denominator, baseline period, target, observation window, guardrail, reviewer and cost ceiling. Compare similar buyer mix, age and dispute status. Show exclusions, unresolved cases and founder help. Preserve usual care and all holds for comparison cases.
4. **Ask for renewal.** Use the [30-day pilot](../../PILOT.md) and actual net settled payments. Track paid retention and monthly contribution per business after refunds, provider fees, model spend, hosting and support time. Track acquisition and onboarding separately. Unknown costs stay unknown. Do not attribute every receipt to Twerz.
5. **Decide per feature.** Keep, revise or retire it using independently completed work, customer outcomes, harm and margin. A faster action with more wrong demands fails. Authorise a customer claim only for the tested edition, environment, language, provider and workflow. Revoke it on regression or loss of eligibility.

**Worked example for every review.** Friday's ₹50,000 commitment on an ₹80,000 bill has ₹30,000 verified. On Monday, if records are fresh and all checks pass, show ₹50,000 outstanding and ₹20,000 still missing from that promise. If the buyer reports a second transfer, stop outreach immediately. After accounts matches it and the owner approves ₹20,000, show ₹30,000 outstanding, zero current shortfall and ₹20,000 missed on Friday. An unresolved claim still blocks contact. This single journey connects imports, AI, communications, buyer access, settlement and forecasts.
