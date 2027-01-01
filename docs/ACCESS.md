# Phase 04 access guide

For Phase 4 use the [private admin panel, staff commands and rollback guide](redesign/signup/ADMIN.md). The current schema head is **0028**. Verify with `alembic current --check-heads` before starting matching services.

For Phase 3 business setup, trials, support and renewal see [Onboarding and rollback for revision 0019](redesign/signup/ONBOARDING.md).

For direct Google, email codes, transfers and app-managed security use the [current setup guide](redesign/signup/AUTH-SETUP.md). The local fixture instructions below use a separate database.

Use a local synthetic database only. Follow [the root setup](../README.md) first. Stop the old API before upgrading. The Compose migration job runs privileged role setup before Alembic, including on existing volumes. Revision `0004` removes the previous direct identity grants. Restart the updated API after migration. The equivalent host commands from the application root are

```powershell
uv run --directory services/core --locked python -m twerz.setup_local
uv run --directory services/core --locked alembic upgrade head
```

## Try sign-in

Leave the database and Vite running. Stop the existing API before starting this one. In PowerShell from the root, issue an invitation on a private terminal and start the local API.

```powershell
$env:TWERZ_LOCAL_IDENTITY = "true"
uv run --directory services/core --locked python -m twerz.first_owner
uv run --directory services/core --locked uvicorn twerz.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

At the hidden email prompt enter `owner@example.test`. Only the three fixture addresses are accepted with local identity enabled. The privileged command requires a private interactive terminal and displays a single code. It never sends email. In managed mode the administrator can specify a different authorised address. Managed customers use direct Google or enabled work-email codes, then a Twerz passkey or authenticator. For a hosted environment use only the [restricted operator procedure](../infra/FIRST-OWNER.md#invite-and-reconcile). No business exists until acceptance.

Open [Twerz](http://localhost:5173/login?local=1) using localhost for the configured origin and secure cookies. Choose owner@example.test. Enter the one-time code, check the new business box, and confirm a synthetic name and language. Expiry is 24 hours. An unused invitation creates no business. Never paste codes in logs or chat.

Create a viewer invitation for viewer@example.test. Copy the code privately, sign out, reopen the local login link, choose the viewer account and accept without checking the new business box. Confirm the viewer has no invitation control. Invitations do not send email. To test switching, repeat the first-owner command and accept a second code with a different synthetic name under the same owner.

Stop the temporary API with Ctrl+C, run `Remove-Item Env:TWERZ_LOCAL_IDENTITY` in that terminal and restart with the normal README command. The flag defaults to false. Reusing a local session against another issuer fails. Development accounts share fixed synthetic identities across runs and must never share a database with real users.

## Public owner registration and access terms

See the [0017 setup, managed identity contract, admin grants and rollback](redesign/signup/README.md). For a team or first-owner invitation open `/join` with the invited address. Only a first owner checks the new business box. An unused first-owner code blocks duplicate issuance to that address until it expires. Invitations grant no automatic trial. Dedicated staff must use `/admin`. Self-service businesses start with the trial eligibility check. Team invitations still require the matching verified email and single-use code.

## Identity configuration

The development launcher uses http://localhost:5174 and Google returns to /api/v1/auth/google/callback. Use the [direct Google configuration](redesign/signup/AUTH-SETUP.md) for exact settings. The backend requires its own passkey or authenticator challenge for all managed users.

The API stores five-minute login challenges, consumes state once with a browser binding, and exchanges codes outside transactions. It verifies signed claims before linking by issuer and subject. Cookies are host-only, Secure, HttpOnly and SameSite=Lax. The eight-hour session rotates on acceptance and selection. Mutations require the exact origin and a session-bound CSRF header. Local login has no existing session and requires the origin. Logout revokes the application session. Provider-wide sign-out is separate.

## PostgreSQL boundaries

- Privileged setup uses the local Compose administrator and `TWERZ_DB_PASSWORD`. Alembic uses that connection for DDL and ownership transfer. Setup creates a restricted NOLOGIN owner, `twerz_schema`, a business login, `twerz_runtime`, and a separate sign-in login, `twerz_identity`. Supply distinct `TWERZ_RUNTIME_PASSWORD` and `TWERZ_IDENTITY_PASSWORD` values before setup. The latter login can start or consume browser-bound challenges and record a validated identity through restricted functions and browser-bound factor policies. It cannot read business tables. The business login cannot mint sessions, access challenge rows, write audit rows directly or change membership tables. Both pools run inside the same trusted API process. Changing the environment does not rotate existing passwords. Synthetic defaults are local only. Never give a deployed runtime the setup secret or mount the shared local .env there.
- The API sets the session digest with transaction-local `set_config`. User lookup is scoped by verified identity during sign-in or by the session afterward. The private `choices()` function reads only current memberships for that session before any business context exists. Its table owner can read memberships without invoking the same policy recursively. Business selection validates the submitted ID against these choices.
- `redeem` bootstraps invited membership. When public signup is enabled, `register_reviewed` creates an owner membership with access terms. It locks the verified session and the matching unexpired invitation. The first acceptance creates a business, membership, audit and outbox together. Subsequent invitations require the issuing owner to remain active. Reuse fails. Removal blocks all prior invitations for the same identity and business. Only a new invitation can reactivate a removed member, using the newly granted role. Unknown roles are excluded from both selection and row policies.
- After live verification the API sets the selected business for that transaction. Row policies independently check the session, business and role. Composite references prevent a contact pointing to another business's buyer. Membership disablement or role change deletes that user's sessions and expires their outstanding invitations. The runtime cannot change memberships or edit audit history. Administrators remain trusted. The API is the trusted identity boundary and database credentials must stay private.
- Test fixtures create a unique local database, rehearse head → 0001 → head, run access checks through the runtime login and drop only that disposable database. The [rollback commands](../README.md#inspect-and-stop) remove Phase 04 tables and functions on an empty disposable database. The downgrade to 0003 refuses administrative audit records that require the new actor field. For a populated database use a verified pre-upgrade backup with the matching application version, or fix forward. Never delete audit records to force a downgrade. Cluster roles persist for reuse. Back up and verify recovery before any destructive rollback outside disposable tests.

## Invitation retries and audit

The form is scoped to the selected business and session. A session refresh that changes either discards the draft and code. The API compares the submitted business ID with its live selection and rejects a mismatch. The browser never chooses the authoritative tenant.

After a lost response, resubmit the unchanged form in the same session. The browser retains one request UUID in memory for that attempt. The server reproduces the code using a session-keyed HMAC over the business and request IDs and stores only the digest. A matching live retry returns the same code and writes no second event. A conflicting payload, consumed code or expired request returns 409. A reload, new session or edited form starts a separate attempt. No code or credentials are saved in browser storage.

Audit records link invitation UUIDs, user IDs, assigned roles, membership versions, reasons and tenant-specific session identifiers. Administrative changes record the database actor. First-owner issuance is recorded in the new business during acceptance. Session selection, selected-business logout, role changes, removal, forced revocation and reactivation append events and outbox entries in the same transaction. Historical rows from older revisions retain their original detail.

## Bounded cleanup

Run the following as a privileged local maintenance operation. Each invocation removes at most 250 expired challenges and 250 expired sessions, plus 250 invitations more than seven days past expiry. It skips locked rows and prints counts only. Repeat as needed until the backlog drains. Expiry checks are enforced even if cleanup has never run. Audit records and outbox rows remain intact.

```powershell
uv run --directory services/core --locked python -m twerz.first_owner --cleanup
```

The seven-day grace period is a local operating default. Review retention before live use. No scheduled process or external integration is enabled.
