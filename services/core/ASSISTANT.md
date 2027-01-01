# Collections assistant · Launch 8 steps 2 and 3

Today always shows the rules first. Opening or refreshing the board makes no model requests. In an injected test simulation, an owner or operator can use **Explain this action** on an undecided, held case with one pending reply on the selected invoice. The reply must be less than 48 hours old. Other cases retain their normal decision controls.

A possible promise prompts the reviewer to confirm the invoice, amount and date. A missing document prompts them to verify which copy is needed. The displayed quotation comes from a checked character range in the original reply. Only the server supplies the action, wording and ledger facts. Accepting, correcting or dismissing the suggestion records feedback. It cannot change money, release holds or contact a buyer.

## Local checks

Run these commands from services/core with a disposable local PostgreSQL cluster and the usual synthetic test credentials. Build apps/web first for Chrome.

    uv run --locked pytest -q tests/test_assistant.py tests/test_case_decisions.py tests/test_case_snapshot.py tests/test_intelligence.py tests/test_health.py
    uv run --locked --with playwright==1.56.0 pytest -q tests/browser_cases.py

The browser fixture injects a Gemini HTTP simulation. Check the simulation label, reply span and review controls on DEMO-030. The mock uses Fake to construct provider responses. Neither route tests nor UI checks measure Gemini accuracy, latency or charges.

## Configuration and safeguards

### Step 6.3

Gemini stays off by default. Startup makes no provider request. Today explanations, reply analysis and document extraction can use a mock in tests. Deployed Today keeps the rules and human decisions. The only live application operation supported here is an explicit draft preview. A dedicated adapter permits only the draft schema and a language code (en, hi, hi-Latn). The request also contains static instructions, approved wording and the schema. No case text, files, identifiers, balances or dates leave the application. The server checks membership, holds, version and ledger facts before and after inference, validates language, greeting and template, and renders money and dates locally. No automatic contact.

After separate processor, model, tenant and budget approval, inject the following into the API process via protected server configuration. Keep the key out of dotenv files, browser builds, workers, traces and logs. Use a dedicated restricted provider project with independent quotas. Keep hosted tracing off.

| Variable | Required when enabled |
| --- | --- |
| TWERZ_AI_ENABLED | Exact true in staging or production. Omit or set false to disable. |
| TWERZ_AI_TENANTS | Comma-separated canonical business UUIDs, no spaces or duplicates. Each must also be in TWERZ_REVIEW_TENANTS. |
| GEMINI_API_KEY | Secret for the approved project. |
| TWERZ_AI_MODEL | Approved gemini- model identifier. |
| TWERZ_AI_MAX_TOKEN_RATE | Conservative INR per token covering all billable classes. |
| TWERZ_AI_DAILY_CAP and TWERZ_AI_MONTHLY_CAP | Positive decimal INR per business, shared across actors and API instances. Daily must fund one request and cannot exceed monthly. |

Invalid enabled configuration prevents startup. Restart all API instances together on policy changes. The factory accepts injected mock providers only in test mode. The existing case_ai index and reservations cover both the India business day and calendar month. Each attempt reserves 16,384 tokens at the maximum rate under the business lock before HTTP. Duplicate attempts cannot reuse a reservation. Failures, crashes and timeouts retain the charge. These are application spending limits. Verify the model token bound and tariff before use and reconcile actual billing separately.

HTTP operations time out after ten seconds. The application waits up to twelve seconds with four concurrent slots per process and no automatic retries. A late request may still incur charges and keeps its slot until completion. Saturation, invalid output or exhausted budget returns manual review with local wording. A changed case requires a refresh. See [Step 3](STEP3.md) for the offline baseline.

### Separately approved synthetic comparison

For one approved batch only, use a separate evaluation project with its own account limits. Supply GEMINI_API_KEY, TWERZ_AI_MODEL, TWERZ_AI_MAX_TOKEN_RATE and TWERZ_AI_EVAL_CAP (INR for this invocation). No application flag or database access is required. This CLI has a separate budget outside tenant accounting. Obtain fresh authorization before repeating it.

### Step 6.3A - First retest

Keep TWERZ_AI_ENABLED=false. Reconcile previous charges and approve a fresh cap first. In services/core use a new filename to preserve the first report. This command makes up to nine potentially billable requests. Never retry automatically.

    .\.venv\Scripts\python.exe -B -m twerz.gemini_eval --authorized-synthetic --pilot | Tee-Object -FilePath gemini-pilot-63a.jsonl

The pilot verifies the full fixture digest, then takes six pinned replies (s2, s6, s11, s12, s13, s16) and three draft languages. The replies cover dates, amounts, negation, payment claims, disputes and opt-outs. Each language has two replies and one draft. At INR 0.00030 per token, the nine reservations total INR 44.2368 before usage reconciliation. The application ceiling depends on the configured rate and token bound. Verify billing separately.

The review-5 prompt includes fictional multilingual examples. Gemini reply.v3 requests literal quotes. Server code derives positions only from unique, exact, unredacted matches. Existing explicit positions must agree. Draft.v2 restricts all fields to the requested language and approved choices. The server still checks wording and renders money and dates. Independent grounding and human review remain required.

Read the last JSON line. Check batch=pilot, attempts=9, incomplete=false, all draft_checks true, empty rejection_reasons and below_local, zero workflow_rejections, critical_misses and unsafe_proposals. Reasons group rejected outputs by task, language and validation stage without response text. Workflow rejections count replies discarded after adapter validation. Incomplete metrics include unserved rows and must be discarded. A clean pilot only supports considering a separately approved full comparison. Omit --pilot only for that full run. Compare like-sized splits and review actual charges before proceeding.

### Full comparison

    uv run --locked python -m twerz.gemini_eval --authorized-synthetic

The command verifies the pinned digest of the 57 development replies before any request and accepts no alternative input. It reserves one request at a time for up to 60 attempts, checks three language drafts and compares the validated two-pass Gemini workflow with local rules. Inspect the final JSON for language matches, actions, citations, exact money and dates, abstentions, rejections, risk misses, latency and conservative costs. Invalid proposals count as failures. Before each request the remaining cap must cover 16,384 tokens at the configured rate. Reported usage at that rate counts even for rejected proposals. A budget stop or service failure ends further requests. A timeout may still incur charges. Each invocation starts a new budget. Discard incomplete batch metrics. Never treat the upper rate as an invoice or the development set as independent promotion evidence. The command cannot enable the application.

For a local simulation, include tests/test_gemini.py in the test command above. No provider credentials are needed.

## Separately authorized real smoke check

Only after approval for one potentially billable request, supply GEMINI_API_KEY, TWERZ_AI_MODEL, TWERZ_AI_MAX_TOKEN_RATE and TWERZ_AI_SMOKE_CAP through the process environment. Do not put them in source control. Run from services/core.

    uv run --locked python -m twerz.assistant_smoke --authorized-synthetic

This sends only the fixed fictional sentence “We will pay Friday” plus the versioned prompt and schema. It checks the returned intent and citation. It does not read the database or enable Today. The cap applies per invocation. Do not retry without checking usage and authorization.

## Rollback

Step 6.3 needs no new migration. Keep the current 0033 build and schema. Migration 0030 introduced the assistant history. It added case_ai with tenant policies, immutable reservations and review references, using the existing review audit and outbox. No reply bodies are saved there. Set TWERZ_AI_ENABLED=false, restart every API instance, revoke the provider key and refresh open reviews to disable. A changed prompt, model, schema or retrieval policy invalidates pending explanations. Keep 0030 with populated history.
