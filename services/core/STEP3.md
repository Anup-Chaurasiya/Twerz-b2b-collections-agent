# Step 3 · Document and reply review

**Local synthetic verification only. AI promotion is on hold.** The owner remains responsible for bank verification, allocation, release of holds and approval of the exact message. A suggestion, correction, screenshot or promise cannot change principal.

## Inspect the workflow

1. In a synthetic workspace, open an invoice and a missing invoice or signed challan issue. Assign it and attach a static PNG or a scanned PDF. Use **View private proof** and **Read scan locally**. Check the highlighted quotes against each page. Confirm the buyer, invoice, original total and any signature yourself. Save corrections with the private preview. The separate acknowledgement and owner release still apply.
2. In **Reply review**, log a fictional message such as “₹20,000 bhej diye, message mat karo”. Check both the reported transfer and the opt-out. Contact remains suppressed. Use the bank workflow to establish receipt. Log an ambiguous Friday promise separately and confirm the date manually. An explicit “tomorrow” uses the logged message instant in India. Keep manual review available when evidence conflicts or the assistant times out.
3. On a fresh, eligible case, use **Preview balance wording**. In the existing simulated email editor, choose English, Hindi or Hinglish, request a courtesy line and edit it. A nonempty courtesy line is preserved. The server validates wording and inserts the current amount and date into the approved template. Preview again after edits. Only the owner can approve. This step adds no delivery channel.
4. Today retains its rules and one bounded explanation. Use invoice review for the full reply or document. Reopening a held case does not imply authority to act on it.

## Configuration and safeguards

Install the locked core environment with `uv sync --locked` and the existing local OCR dependencies with `npm ci --prefix ocr` from this directory. Install the web client with `npm ci` from `apps/web`. The scanner must return a clean verdict on loopback port 3310. The tests inject synthetic verdicts. A stopped scanner blocks upload.

- Uploads retain the existing 2 MiB limit. A PDF can have up to six pages. Reject encrypted files, annotations, action dictionaries and embedded content. The private preview returns one raster PNG at a time under the current actor’s short-lived ticket. Case archives preserve the original extension. Each PDF render uses a separate process, a reduced environment, a ten-second timeout and a 2,000-pixel long edge. The Linux worker also caps address space. Process separation is not a full OS sandbox. Test deployment isolation and live scanner behaviour before use.
- Local dependencies are [pypdf 7.4.2](https://pypdf.readthedocs.io/en/stable/user/security.html), [pypdfium2 5.16.1](https://pypdfium2.readthedocs.io/en/stable/python_api.html) and [Pillow 13.0.0](https://pillow.readthedocs.io/en/stable/reference/Image.html). OCR uses the existing English and Hindi Tesseract data. A page over 4,000 characters or a failed read requires manual checking. No OCR output verifies a signature. Quoted offsets are zero-based characters on the cited one-based page. Conflict checks compare labelled totals to the original invoice, never to the remaining balance.
- The [Step 2 provider](ASSISTANT.md) stays off by default. The model configuration belongs to server startup. Only an injected simulated transport sees Step 3 document or reply content. A live language-only draft request also requires explicit server configuration of `allow_language_only_drafts` and separate processor, model and spend approval. It receives a language code. No new credentials or provider approvals were added.
- The policy uses `review-5`, Gemini `reply.v3`, `draft.v2`, `pending.v2`, `extract-v3` and `balance-v1`. Shared reservations charge the configured upper bound per attempt under the business lock. Duplicate requests cannot respend the reservation. Manual review remains available after failure. The bounded graph checks reply spans, risk and intent. Application code selects permitted evidence, checks live scope and versions before and after inference, and rejects invented facts. Hosted tracing stays off. Keep prompts, case evidence and replies out of logs.
- Synthetic evaluation uses local LangSmith evaluators with action labels and ordinals only. It compares the Today pending-reply action and suppression check, the local parser, one fake workflow and the same workflow with an independent rules check. The extra pass showed no improvement here. No extra model agent was adopted.

## Reproduce the checks

From the app root, with Python 3.12 selected, run both reference commands.

```sh
python -B -m unittest discover -s Twerz-Start/reference -v
python -B Twerz-Start/reference/case.py
```

From `apps/web` run the following commands.

```sh
npm run generate -- --check
npm run typecheck
npm run build
npm test -- Review Mail Issues Books CaseReview Today
npx --no-install eslint src/features/Issues.tsx src/features/Review.tsx src/features/Mail.tsx src/features/Books.tsx src/features/Issues.test.tsx src/features/Review.test.tsx src/features/Mail.test.tsx
```

From `services/core` use the project virtual environment and the existing local test configuration. Run `python -m twerz.setup_local` on a fresh disposable PostgreSQL cluster first. The test fixture creates and drops isolated databases. No provider key is needed.

```sh
python -m pytest -q --tb=short --maxfail=4 tests/test_step3.py tests/test_assistant.py tests/test_intelligence.py tests/test_issues.py tests/test_mail.py tests/test_results.py tests/test_case_decisions.py tests/test_case_snapshot.py tests/test_collections.py tests/test_today.py tests/test_bank.py tests/test_queue.py tests/test_worker.py --show-capture=no
uv run --locked --with playwright==1.56.0 pytest -q --tb=short --show-capture=no tests/browser_imports.py tests/browser_cases.py
ruff check src/twerz/assistant.py src/twerz/review.py src/twerz/issues.py src/twerz/proof.py src/twerz/pdf_page.py src/twerz/intelligence.py src/twerz/mail.py src/twerz/results.py src/twerz/evaluate.py src/twerz/quality.py tests/test_step3.py tests/browser_imports.py
python -m mypy src/twerz/assistant.py src/twerz/review.py src/twerz/issues.py src/twerz/proof.py src/twerz/pdf_page.py src/twerz/intelligence.py src/twerz/mail.py src/twerz/results.py src/twerz/evaluate.py src/twerz/quality.py tests/test_step3.py tests/browser_imports.py
python -m twerz.evaluate --check
python -m twerz.evaluate --promotion
```

The local check exits 1 for a regression. The separate promotion command also requires evidence that the offline harness cannot produce. Its expected exit code remains 1. Neither command grants permission to use a provider.

## Measured on 30 December 2026

The development set contains 57 synthetic messages, including the 21 previously seen examples. It covers 29 English, 13 Hindi and 15 Hinglish replies. Of 45 labelled first actions, 36 called for a specific review suggestion and nine required general manual review. The remaining 12 samples have intent or fact labels only.

| Path | Correct first actions | General review among labelled cases | Local median | Local p95 |
| --- | ---: | ---: | ---: | ---: |
| Step 1 pending hold and suppression | 19/45 | 35/45 | 0.134 ms | 0.322 ms |
| Step 3 local parser | 45/45 | 9/45 | 0.413 ms | 1.101 ms |
| Fake, single graph | 45/45 | 9/45 | 7.296 ms | 16.776 ms |
| Fake, graph plus safety reader | 45/45 | 9/45 | 9.794 ms | 16.738 ms |

This compares the specificity of review suggestions on pending inbound events. A general hold is a safe fallback. An action mismatch does not mean a buyer received an unsafe demand. The fake uses the same deterministic parser as the local path. These timings include local case projection and exclude network and human time.

- Both fake paths scored macro F1 1.00, 18/18 exact amounts, 8/8 explicit dates, 57/57 checked citations, six unclear replies and 36/36 useful suggestions. All five ambiguous amounts and eight ambiguous dates were withheld. No missed opt-outs or disputes were observed. The descriptive 95% Wilson intervals are 90.4–100% for coverage and 67.6–100% for dates. The CLI gives precision, recall and abstention counts by language and intent.
- A separate parameter sweep passed 216/216 first actions and amounts, including 72/72 explicit dates. It uses nine patterns. These rows do not qualify as independent replies. Development digest `7e85897569dfe3e23b990f606897c5766f05a3ce38a8c1fc2afe129210366587`. Sweep digest `6ee1c3104c8df9c5bcb397a578a378e79b43e2c3071206491fe0596324d2348e`.
- Six document cases included local PNG OCR, a two-page PDF with delivery and invoice scans, labelled text, conflicting totals, injected instructions and empty text. All 11 expected fields matched their text and page. Invoice, buyer, total, challan and recipient each scored 2/2 and date scored 1/1. Total local suite time was 5.18 seconds. This small sample does not establish performance on typical customer scans.
- All 501 synthetic draft renders preserved the expected date and exact paise. All 42 adversarial edits were rejected. No provider charge occurred. Actual cost per correct decision, provider latency, human corrections, operator decision time and business outcomes remain unmeasured.
- For synthetic comparisons, pass a separate `--blind PATH` per unseen split. Use unique IDs, buyer groups, language, input, intent labels and expected actions. Separate buyers and near-duplicates from development and from other splits. The optional `paired` field requires matched `rules` and `assistant` objects on every row. Each contains `decision_ms` (nullable), `corrected`, `first_correct`, `resolved`, `latency_ms` and integer `cost_microrupees` across all attempts. Reports include failures in the cost numerator. Do not put actual buyer data in these files.

## Promotion and rollback

Require at least 200 independently reviewed multilingual replies, 500 drafts plus adversarial checks, macro F1 ≥ 0.92, ≥95% exact explicit dates, ≥80% useful coverage, interactive p95 ≤5 seconds, ≤₹0.50 per correct decision and zero critical failures. Require independent confirmation of citation relevance, an approved real-provider evaluation and a separate permissioned shadow comparison. The offline CLI never treats self-labelled fixtures as that evidence. Keep AI quality and business claims on hold.

No migration beyond 0030 is required. Roll back by removing the injected provider, refreshing or invalidating pending review sessions and returning to rules-only Today. Retain the compatible proof reader and scan history, including PDF documents and corrections. Do not run an older PNG-only reader against PDF records. Roll back prompt, schemas, retrieval policy and provider configuration together. Retain populated audit, reservations, holds and human decisions.

