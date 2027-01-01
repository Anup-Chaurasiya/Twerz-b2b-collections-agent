# Step 5 · Reviewed collections email

This workflow runs only with local fixture identities and synthetic data. The sender is collections@example.test. The recipient must be a fictional @example.test address. There is no external mail client, live credential, automatic delivery mode, tracking pixel or WhatsApp path. Authentication mail stays separate.

## Try the workflow

1. In a disposable local workspace, run `uv run --locked alembic upgrade head` from services/core. The API and worker must use the same database. Migration 0032 adds a private job table, transaction scope and audit support. Keep existing service roles separate.
2. Open an overdue invoice as the owner. Expand **Simulated email · owner review**. Confirm the bank check only against the synthetic fixture. Enable simulated email and choose weekday hours and the rolling 24-hour buyer cap. Verify one fictional accounts contact and grant balance permission. Record any manual contact against that same cap.
3. Set the email language and reminder rule. The limit is buyer exposure in integer paise. The preview keeps each bill separate and shows its current open amount, recipient, upcoming India dates and reasons for skipping. A future day needs a new bank check. Changing the policy or recipient requires reviewing the rule again.
4. From services/core run `uv run --locked python -m twerz.mail_jobs --watch` for one-minute checks, or omit `--watch` for one pass. The scheduler defaults to off. Closing the browser does not delete work. Keep the worker running during the local drill. It checks the current day without replaying missed days.
5. Shadow mode records eligibility and lets the owner compare a send or skip decision. An optional end date approves the displayed fixed template for **shadow evaluation only** for up to 30 days. Free text and attachments never qualify for standing approval.
6. In owner review mode, check the courtesy line, subject, recipient, amount and date. Approve the exact preview. Refresh email after a worker pass. A hold, changed balance, changed authority, cancelled approval, expired bank check or opt-out must prevent handoff. Approval expires after 24 hours at the latest. The local inbox records acceptance. Delivery and read events are separate.
7. Use **Stop schedule** or disable business email to invalidate queued work. Cancel individual approvals before submission. For a manual fallback, switch the rule off, verify the bank and recipient again, then compose and review a fresh draft. **Dispatch or reconcile** operates only on the manual local simulator. Never bypass a hold or contact a real buyer.

## Synthetic callback and reply drill

The test adapter in `src/twerz/mail_jobs.py` accepts only one envelope per submission. Submission and lookup run outside database transactions. A transaction-scoped job checks live membership and the approval version under the books lock. A committed handoff prevents another worker from resubmitting. Only explicit temporary non-acceptance permits another attempt after 5 then 10 minutes. A crash or timeout requires lookup after two minutes. A still-unknown result pauses mail. The built-in sink has no external status service and returns unknown on lookup. Keep such attempts blocked until a verified event or a separately injected test lookup resolves them.

For the synthetic event route only, configure one test business UUID as TWERZ_MAIL_TEST_ACCOUNT and an independent random key of at least 32 characters as TWERZ_MAIL_TEST_KEY. TWERZ_MAIL_TEST_PREVIOUS accepts the retiring key during a rotation drill. Remove it when the drill ends. Keep values out of source, logs and screenshots. The test suite supplies temporary values.

POST /api/v1/mail/local-events accepts at most 8192 bytes and 120 attempts per process per minute. Send the Unix timestamp in X-Mail-Time and lowercase hexadecimal HMAC-SHA256 in X-Mail-Signature. Sign the UTF-8 prefix `local.{account}.{timestamp}.` followed by the exact body. Clock tolerance is five minutes. Use a unique event UUID and the stored submission, invoice, sender, kind and optional message. Identical retries are acknowledged without another effect. Changed replays are refused. See `tests/test_mail.py` for complete synthetic fixtures. This contract is local only.

A matched reply creates uncertain evidence for Step 3 review. Open the invoice to check source spans and manually correct the proposed intent, amount or date. Keep unclear or mixed replies on hold. Only verified bank evidence and approved allocations change cash. If suggestions are unavailable, read the source and use manual review. Check unknown threads, mismatches, automated replies, bounces and complaints before resuming. A business with no registered jobs cannot resolve a thread. Investigate rejected events in the synthetic harness. Keep suppressions and reconciliation active during a pause. Document incident review before resuming and replace invalid rules and approvals. Resuming never clears an opt-out.

## Recovery and release boundary

Keep the API and worker on 0032. To roll back behavior, turn off schedules and disable simulated email. Reconcile pending handoffs before stopping the worker. Preserve the journal, audit, outbox and job history. Only an empty job table permits `uv run --locked alembic downgrade 0031`. Use a forward correction for populated systems.

A real provider, permitted use, domain and sender verification, SPF/DKIM/DMARC alignment, TLS, reputation, bounce and unsubscribe handling, processing terms, retention, cost limits and outage monitoring all remain unverified. Require separate environment and business approval, provider-specific callback and reconciliation proof, monitored shadow results and manual delivery evidence before any live expansion. The local incident signals are injected. No external service was evaluated.

## Replay focused checks

Run the two reference commands in the repository instructions from the root with the project Python. From services/core on the configured loopback test cluster run

```sh
uv run --locked pytest -q --tb=short --show-capture=no tests/test_mail.py tests/test_worker.py tests/recovery_worker.py tests/test_step3.py tests/test_case_decisions.py tests/test_health.py tests/test_assistant.py tests/test_email_login.py
uv run --locked ruff check src/twerz/mail.py src/twerz/mail_jobs.py src/twerz/api.py migrations/versions/0032_mail.py tests/test_mail.py tests/test_health.py tests/browser_imports.py
uv run --locked mypy src migrations/versions/0032_mail.py tests/test_mail.py tests/test_health.py tests/browser_imports.py
```

From apps/web run

```sh
node generate.js --check
npm run typecheck
npm run test -- Mail.test Review.test
npm run build
npx --no-install eslint src/features/Mail.tsx src/features/Mail.test.tsx
```

After the build, from services/core run `uv run --offline --locked --with playwright==1.56.0 pytest -q tests/browser_imports.py --tb=short --show-capture=no` with local Chrome.
