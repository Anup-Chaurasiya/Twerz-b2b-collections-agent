# Running one Phase 6 task

Use this contract with the [roadmap](README.md) and **one** selected section. A reference to a future step describes a boundary. It does not authorise implementing that step.

## Before editing

1. Follow applicable `AGENTS.md` files. Read `Twerz-Start/START-HERE.md`, `docs/STATUS.md`, `docs/PRODUCT.md`, `docs/DECISIONS.md`, the cited original phase files and guide sections. Inspect `git status --short --branch`, staged and unstaged diffs, untracked overlaps, relevant code, migrations and tests. Preserve existing work. Work in `services/core` and `apps/web` as applicable. The separate landing project and legacy directories stay untouched.
2. For a build, check the entry evidence in E00 and the selected brief. Confirm the preceding letter passed local checks and review. If a required decision, data source or permission is missing, state what is safe to complete, finish that part only and record HOLD with the exact missing evidence. Skip optional dependencies. Never create a result or approval to advance. E00 and E05A are assessments.
3. In one sentence describe what the user can do after this change. Write a failing acceptance test or reproduce the gap. Implement the smallest complete path through storage, server, worker and UI as relevant. Keep the existing manual route. No dead buttons, fabricated results, silent success, unreviewed dependency or parallel replacement system.
4. For each external dependency, check current official documentation. Record provider, version, eligible use, region, sender or merchant model, processor terms, credentials required by name, price and limits, replay contract, incident owner and fallback. Examples in the briefs are candidates. Select one approved provider per job. Implement its real protocol behind a typed adapter using local fixtures and an injected transport. If selection or permission is missing, keep the production adapter outstanding. Do not label simulation as integration.

## Implementation contract

- **Boundaries.** Live server membership selects the business. Check role and purpose in the transaction. Owner approves cash, contact policy and sensitive exports. Operator prepares. Viewer cannot write. Platform administration grants no access to a supplier's books. Buyer, device, webhook and worker identities need separate server-issued capabilities bound to exact resources. Recheck revocation and current scope at every read, mutation, retry, resume and download. Test tenant-qualified keys, restrictive PostgreSQL policies as the runtime role, pooled connections, caches, jobs, private files and non-disclosing denials. See [OWASP tenant guidance](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html).
- **Amounts and time.** Commit integer INR paise. Use Decimal for rates and explicit rounding. Pass paise as strings where browser precision is at risk. Save UTC instants, source dates and an injectable Asia/Kolkata clock. Preserve opening snapshots, later events and linked corrections. Only verified bank evidence with approved allocations counts as received principal. Claims, promises, provider events, book changes and forecasts are separate. Distinguish invoice balance, shortfall at cutoff and current shortfall.
- **Durability.** Bind each operation ID to scope, actor, intent and request hash. Replay the same result only after fresh authorisation. Reject changed payloads and stale versions. Lock affected rows consistently. Commit state, audit and outbox atomically. Journal attempts before external work. Invoke providers outside transactions. Reconcile unknown outcomes before any retry. Use bounded backoff, lease fencing, dead-letter review, redacted diagnostics and a named recovery path.
- **Incoming events.** Keep provider routes separate from browser and simulator routes. Bound body size and rate. Verify the documented signature over the exact required representation before trusting data. Check account, environment, replay ID, timestamp where supported and key rotation. Derive tenant from verified registration and stored object mapping. Reject ambiguous ownership. Durably record and deduplicate before acknowledgement. Process delayed, duplicate, reordered and missing events against canonical provider state. Quarantine discrepancies. No arbitrary URLs from callbacks.
- **Private data.** Use synthetic fixtures only. No customer records, contact details, evidence, tokens, prompt bodies or secrets in Git, chat, model calls, metrics, logs or CI artifacts. Keep private records outside this repo. Specify data minimisation, approved purpose, retention, deletion, legal holds, backups and incident ownership. Quarantine and scan uploads before private use. Separate environments and credentials. Hosted tracing, paid services and outbound traffic default off.
- **Contact.** E01 governs every demand, including retries and scheduled work. Apply risk holds before suggestions. No fallback to another channel to evade a refusal. No free-form AI delivery, filing, collection threats or automatic escalation. No provider auto-reminders that bypass app decisions.
- **Usability.** One primary action and a plain reason, source, as-of time, responsible person and safe way back. Design for keyboard, 360 px, desktop, zoom, Hindi wrapping, English and readable Indian amounts. Exercise empty, loading, slow, failed, denied, expired, stale, offline and double-submit states. Never queue financial or contact changes offline. Refresh conflicts and require a fresh decision.
- **Change control.** Use typed FastAPI contracts, generated clients, Alembic migrations and locked uv/npm dependencies. Preserve historical rows on rollback. Document configuration, deployment order, migration from the actual head, expanded schema compatibility, scoped disable, backfill, verification and recovery. A new release needs a way to turn off the feature while still reconciling in-flight events.
- **Release wiring.** In the worktree reviewed for this plan, `api.py` compares hosted readiness with Alembic head `0019` and only mounts `mail.routes` locally and in tests. When the schema changes, keep the expected head, health tests, worker compatibility and release instructions aligned. Demonstrate rejection of a mismatched schema. Register newly approved production routes separately. Never expose the simulator or weaken the readiness check to make a test pass.

## Evidence to run

Always run the two independent root checks. On Windows substitute `services/core/.venv/Scripts/python.exe` for `python` if needed.

```powershell
python -B -m unittest discover -s Twerz-Start/reference -v
python -B Twerz-Start/reference/case.py
git diff --check
```

For implementation, inspect [verification](../../scripts/verify.py) and [CI](../../.github/workflows/check.yml) first. Use an isolated, disposable PostgreSQL cluster. The verification script installs dependencies and upgrades its configured database. Never point it at an existing business database. Run the relevant subset for each change and the full suite before proposing release. Examples from the root follow.

```powershell
uv run --directory services/core --locked ruff format --check .
uv run --directory services/core --locked ruff check .
uv run --directory services/core --locked mypy src migrations tests
uv run --directory services/core --locked pytest -q
uv run --directory services/core --locked pytest -q tests/recovery_worker.py
npm.cmd --prefix apps/web run generate -- --check
npm.cmd --prefix apps/web run lint
npm.cmd --prefix apps/web run typecheck
npm.cmd --prefix apps/web test
npm.cmd --prefix apps/web run build
uv run --directory services/core --locked --with playwright==1.56.0 pytest -q tests/browser_imports.py
services/core/.venv/Scripts/python.exe -B infra/check_release.py
```

Regenerate with `npm.cmd --prefix apps/web run generate` when contracts change. Add and run the selected feature's focused browser journey. Use a separate invocation for recovery. Exercise clean and populated upgrades, prior build compatibility, rollback or safe refusal, concurrency with bank approvals, worker crash and recovery, and two businesses sharing external IDs. Run `tests/mixed_load.py` separately for hot paths. Record load size, p95, queue lag and cost. Keep the reference independent of production imports.

Use the [three-invoice scenario](../../Twerz-Start/fixtures/README.md) for impacted workflows. From ₹3,50,000 opening, unique credits ₹1,60,000 include ₹1,30,000 allocated and ₹30,000 unmatched. Open principal is ₹2,20,000. Re-import changes nothing. In a separate branch reverse R1, replay the file and verify A returns to ₹2,40,000 while B and C are unchanged. The unverified claim alone never changes principal.

## Close each task

Append a concise entry to `docs/STATUS.md` with ID, scope, files, overlaps, exact commands, outcomes, unrun dependencies, inspection steps, rollback and **one** next action. Keep private sign-offs elsewhere. Return separate local, provider, staged and live verdicts. A skipped check stays unverified. Stop. No staging of files, push, DNS changes, deployment, billing, messages, customer invitations or data exports.

## Review one step

Replace `E03B` in these examples with the selected ID.

```text
Review only E03B using docs/expansion/README.md, RUN.md and the matching brief. Follow AGENTS.md. Inspect the current diff, untracked scope, tests and evidence read-only. Trace one successful journey and the worst failure through permissions, stale data, money, jobs, retries and UI. Report findings by severity with file locations, reproduction steps, missing proof and a local pass or hold decision. No edits or external actions. Stop.
```

## Fix one step

```text
Stay in E03B under docs/expansion/RUN.md and the matching brief. Reproduce the highest-severity open finding, add a failing regression test, fix the cause and rerun affected checks and both references. Preserve unrelated work and all protections. Record evidence and remaining gaps in docs/STATUS.md. Do not weaken a test, start the next step, push, deploy or activate a provider. Stop.
```

## Verify one real integration

Use after local review when the feature needs an outside system. Replace `E04` with its feature ID. This prompt grants no permission by itself. A permitted sandbox run is a separate task from building the adapter. Document the test account, approved destination, spend ceiling, environment, time window, owner and cleanup privately. Never share credentials with Codex.

```text
Verify only the E04 integration against docs/expansion/E04.md and docs/expansion/RUN.md. First check whether this exact sandbox, operation, test identities and budget have separate explicit authorisation. If any are missing, run only offline contract checks, give the exact remaining test procedure and record HOLD. If authorised, exercise the real adapter only in that isolated test scope with synthetic data. Prove one success, one rejection, an interrupted request, replay, reconciliation and shutdown. Keep credentials and payloads out of output. Record redacted evidence and unverified cases in docs/STATUS.md. No production access, customer contact, real funds, deployment or later work. Stop.
```

For device testing use a disposable company. For AI, evaluate an approved model with synthetic evidence and explicit spend limits. For payments use test instruments, simulated settlement and separate bank fixtures. Record what the sandbox cannot demonstrate. Never send a restricted message as a test.

## Release review for one capability

Run this after the last letter of a feature. Repeat after a material policy, provider, release, prompt or model change.

```text
Assess only E03 for release using docs/expansion/RUN.md, the matching brief, docs/STATUS.md and infra release guidance. Inspect evidence without changing code, enabling features, contacting anyone or processing customer data. Return pass, hold or unverified for each stage below, the exact supported scope, unresolved risks, rollback owner, next check and what can truthfully be sold today. Report no approvals by inference. Stop.
```

| Stage | Evidence required to move on |
| --- | --- |
| Local | Reviewed implementation and tests pass. Manual fallback, denial, replay, recovery, migration and redacted telemetry demonstrated. |
| Provider or device | Separate authorisation for the specific sandbox, test identities, costs and use. Record a successful real protocol exchange, negative response, interrupted exchange and reconciliation. A mock proves only the local contract. If no integration applies, justify that decision. |
| Hosted staging | Existing [release](../../infra/RELEASE.md), [operations](../../infra/OPERATIONS.md) and [first-owner](../../infra/FIRST-OWNER.md) requirements. Record build digest, isolation, support rota, alerts, scan, load, backup age, timed restore, rollback drill and reconciled totals. Review privacy, policy, security and costs with responsible humans. |
| Shadow | With separate authorisation compare proposed decisions against human decisions on eligible cases. No external effects. Include exclusions, disagreement examples, denominator and per-business cost. Review all high-risk discrepancies and agree pause limits before proceeding. |
| Limited live | Separate signed decision for one business, one use and a bounded population, rate, spend, time window and named on-call owner. Start with individual approvals where applicable. Check real results and support burden. Expand only after the observation window and a fresh decision. |
| Customer claim | Owner verifies actual end-to-end operation and recovery in the intended environment. Record feature, supported scope, exclusions, evidence date, review expiry, approver and exact permitted wording privately. Every other scope remains unavailable. Withdraw stale claims. |

**Stop immediately** on an unauthorised disclosure, wrong demand, duplicate effect, incorrect entitlement or unexplained cash difference. Pause the narrowest safe scope, then broaden if impact is unclear. Keep inbound stop signals and reconciliation running. Preserve evidence, assess affected businesses, follow incident procedures, correct with linked events and verify before a named restart. Set monitored limits for lag, errors, drift, cost and unresolved attempts before trial. Missing thresholds keep automation off. A rollback cannot unsend mail or reverse an external payment.
