# Direct Google sign-in for Twerz

Original migration proposal. See [the current runbook](AUTH-SETUP.md) for the implementation. Account transfers change the existing provider key after verification and retain the same user UUID and factor handle. The old release must remain separately available for legacy proof. Keep Auth0 running until both Google and work-email users have a tested way back into the same account. No live credentials, provider settings or customer data change in this plan.

## Target customer journey

1. Choose Google or work email. Google handles Google credentials and consent. Twerz owns the backend callback, local accounts, sessions, security factors and business access.
2. Verify identity, then enroll or verify a passkey or authenticator. An incomplete or expired attempt grants no business access.
3. With public registration enabled, a new verified customer reviews a business name and language and creates a workspace without a code. Run existing trial checks under lock once. Show the actual access decision before import.
4. Import a synthetic invoice file, review totals, confirm, sign out and return. Open the single membership or offer a business picker. Preserve deliberate additional business creation. Separate staff access and explicit team joining from public owner signup.

## 1. Inventory and prepare

- Map the current flows in `services/core/src/twerz/{config,identity,access,factors}.py`, the identity SQL functions, session lookup, migrations 0017–0021, web Access, Security, Setup, Welcome and the local launcher. Inventory affected account counts privately by method and enrollment state. Include staff, team members, email-only accounts and users with several businesses.
- Capture baseline synthetic tests with providers off. Verify encrypted backups, database restore, factor key recovery and emergency administrator access. Define a verified, audited recovery process for lost factors before migration.
- Use separate Google Cloud projects or OAuth web clients per environment, independent of the landing site. Configure branding, audience, test users, support and privacy details. Keep the existing Auth0 client and redirect working during transition.
- Register an exact new redirect such as `http://localhost:5174/api/v1/auth/google/callback` for this development stack. Register the exact HTTPS staging and production equivalents separately. Keep the existing callback untouched. Preserve each deployed hostname and passkey relying party ID.
- Add server-only Google client ID and secret, provider enablement and migration flags. Default off. Keep origin, factor key, database roles and public signup controls separate. Update validated settings, example configuration, release profiles, secret rotation and startup checks. No Google secret in Vite or source control.

## 2. Preserve account continuity first

- Add a provider identity mapping with a unique issuer and subject pair pointing to the stable internal user ID. Backfill existing identities idempotently. Reconcile counts and uniqueness before changing reads. Keep the original identifiers for rollback. Protect writes with restricted database functions and preserve tenant isolation.
- Migrate factor lookup from issuer and principal to the stable account, preserving passkey handles, credential IDs, encrypted TOTP seeds, replay counters and lockouts. Keep pending challenges bound to the intended provider, browser and purpose. Update issuer-bound session validation explicitly. Never relax the issuer check to accept arbitrary providers.
- During overlap, require a fresh legacy sign-in and existing second factor, then a fresh Google verification in a short-lived, single-use linking flow. Show both identities for confirmation. Bind the operation to the session and account. Reject collisions and stale or concurrent links. Never infer a match from email, a provider subject prefix or business name.
- For returning users with no link, offer the old method or reviewed recovery. Prevent silent duplicate accounts and repeat trials. Do not reveal whether someone else's address exists. Keep email-only users supported. Never transfer membership, staff privilege or factors based on an email match.
- Commit link, session revocation, audit and outbox together. Reauthenticate after linking. Verify unchanged user ID, memberships, invitation eligibility, trial history, expiry, invoice totals and admin permissions. Use additive migrations and rehearse rollback on disposable PostgreSQL before enabling writes.

## 3. Implement direct Google OpenID Connect

- Add a typed provider adapter alongside the current adapter. Pin supported libraries with uv. Use Google's [OpenID Connect guide](https://developers.google.com/identity/openid-connect/openid-connect) and [server token verification guidance](https://developers.google.com/identity/gsi/web/guides/verify-google-id-token).
- Start a server-side authorization code flow with S256 PKCE, fresh state, nonce, five-minute expiry and a browser-bound challenge. Request only openid and email. Store an allowlisted return intent server-side. Reject arbitrary redirect URLs. Never use a return route to determine tenant or role.
- Consume the challenge once, validate provider and callback binding and exchange the code outside a database transaction with timeouts. Use trusted Google discovery and cached signing keys with bounded refresh. Validate signature, issuer, audience, authorized party when present, expiry, issued time, nonce, subject and verified email. Canonicalize accepted Google issuers only after verification. Key identity by issuer and subject. For non-Google-hosted addresses require fresh mailbox proof before treating the address as current for invitation or recovery.
- Discard unneeded provider tokens. Never log callback queries, codes, tokens, OTPs or addresses. On refusal, stale state or provider outage, clear pending state and offer a fresh attempt. Never fall back to a weaker method automatically.
- Reuse local factor verification and rotate the secure HttpOnly session on success. Preserve exact-origin CSRF checks, live membership lookup, revocation and application logout. Maintain provider separation for pending sessions. Keep financial and authorization decisions in the existing backend.

## 4. Replace Auth0 work-email delivery

- Preserve the existing code entry experience with a backend-owned OTP flow. Select an approved transactional sender separately. If Google Workspace mail is preferred, verify sender permissions, quotas, deliverability, domain authentication and operational approval before choosing it. Google account login alone does not cover independent work inboxes.
- Use a fake sender by default. Generate short-lived codes securely, store keyed digests, limit attempts and resend frequency by address, browser and network, invalidate old codes, consume once atomically and return uniform responses. Bind to purpose and browser. Keep codes out of logs and plaintext queues. Recheck expiry and authorization before delivery outside transactions. Require separate approval for real sends.
- Link existing email identities through the same proof and recovery rules. Email verification never replaces the enrolled second factor. Test wrong, expired, replayed and delayed codes and provider failure.

## 5. Web, verification and release

- Update the generated API types, login and signup buttons, callback error handling, security prompts, account linking, recovery instructions and admin entry. Keep the no-membership fallback independent of browser storage. Ensure owner signup never requires an invitation, including after a reload.
- Run both root reference checks, backend unit and PostgreSQL integration tests, migration round trips, typecheck, lint, build and Chrome tests. Cover provider mix-ups, invalid claims, duplicate callbacks, disabled signup, lost storage, cross-tenant denial, revoked membership, factor replay, concurrent registration and linking, trial reuse, CSV import and return after logout. Use synthetic fixtures. Verify Google test accounts and real devices separately on approved staging.
- Roll out behind flags to internal test accounts, then a small approved cohort. Track aggregate callback failures, linking conflicts, factor failures, duplicate accounts, trial anomalies and support requests. Pause on any account mismatch, unexpected access or lost factor. Require verified return for every supported account class and an actionable recovery path for remaining unlinked users.
- Roll back by disabling new Google starts and linking, invalidating affected challenges and sessions, and restoring legacy routes for linked users. Retain direct sign-in for already Google-only users behind a controlled fallback or provide verified recovery before disabling it. Preserve mappings, factors, accounts, trials and ledger data. Rehearse this before cutover.
- Remove Auth0 only after work email, staff access, recovery, continuity and rollback pass review. Revoke old secrets, remove callbacks and legacy settings, retire obsolete code in a later migration, document retention and update operator guides. No provider deletion or production change without approval.
