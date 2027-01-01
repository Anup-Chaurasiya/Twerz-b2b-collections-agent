# Private platform administration · Phase 4

Open `/admin` on the application origin in a dedicated staff browser profile. A verified second factor and a separately granted platform role are required. Public signup can stay off. A customer owner, operator or viewer cannot enter by virtue of their business role.

[Desktop directory](admin/directory-1440.png) · [Tablet](admin/directory-820.png) · [Mobile](admin/directory-360.png) · [Trial approval](admin/approval-360.png) · [History](admin/history-1440.png) · [Renewal review](admin/renewal.png)

These Chrome captures use a production web build with synthetic registrations in disposable PostgreSQL. The independent staff journey uses a signed local issuer and virtual passkey. Hosted Google sign-in, email delivery and recovery still require separate verification.

## Upgrade an approved development database

Use the [managed sign-in setup](AUTH-SETUP.md). Keep provider and database credentials out of command arguments, chat and logs. Confirm the target, back up and verify restoration, then stop the old writers. Use a dedicated terminal for each stack. The original development port is 55432. For the separate managed development stack only, set `$env:TWERZ_DB_PORT = '55433'` before database commands in each terminal. Localhost cookies span ports, so use separate browser profiles.

Run from the repository root against the intended database only.

~~~powershell
uv run --directory services/core --locked alembic current
uv run --directory services/core --locked alembic upgrade head
uv run --directory services/core --locked alembic current --check-heads
~~~

Check for **0028** before starting matching web, API and worker builds. Revision 0020 adds the restricted directory, change guards, private role audit and comparison with prior terms. Revision 0021 routes staff replies through a version check and supports custom renewal dates. Existing registrations, invitations, grants and access terms stay in place. No new environment variables or dependencies are required for Phase 4.

## Grant and revoke staff access

1. Use an approved, dedicated identity with no customer memberships. Sign in at `/admin`, enroll a passkey or authenticator and expect **Access denied** before the grant. Sign out.
2. The authorized database operator verifies the exact issuer and subject against the approved identity in the provider console. Use `https://accounts.google.com` without a trailing slash for direct Google. A subject is the provider’s stable account identifier. An email address or business ID cannot substitute for it.
3. In a private interactive terminal configured for that managed environment and database, run the command below. Enter the subject and a short, non-sensitive audit reason at the hidden prompts. Confirm the operation and environment. Keep privileged credentials out of API and worker processes.

~~~powershell
uv run --directory services/core --locked python -m twerz.platform_admin grant
~~~

4. Sign in again at `/admin`. Check **Security** for the account ID, session expiry and permissions. The staff account needs no workspace. Its platform permission covers access terms and owner requests. It grants no access to invoices, buyers, bank evidence, documents or exports.
5. To remove the role, use the same configuration and exact subject with the following command.

~~~powershell
uv run --directory services/core --locked python -m twerz.platform_admin revoke
~~~

Role changes invalidate the account's sessions. Repeating an unchanged operation does nothing. The maintenance audit records the account ID, database principal, operation, time and reason. Keep the individual operator’s authorization record separately when using a shared database principal. After revocation, refresh the open page and verify a fresh sign-in is denied. Never promote a sample account in a persistent database.

## Review business access

- **Businesses** shows all self-registered businesses. Filter by a count, search by name or the first eight or more ID characters and sort by registration, name or expiry. Counts stay global. Invitation-only businesses retain their prior access model.
- **Trial approvals** lists additional businesses awaiting approval. Confirm the full business ID and registered owner. Approve a 14-day trial or activate access. **Expiring trials** shows trials with up to seven days left. A custom extension can restore an expired trial. Paid access cannot be converted into a trial.
- **Manage access** offers 1, 3, 6 and 12 calendar months or a custom last active day. A preset starts from the later of the current expiry and the server time. A custom term ends at the next midnight in India. Enter a reason, review the server's last active day and confirm. Keep sensitive data out of notes.
- **Requests** shows owner messages and replies. Filter open renewals, open support or closed requests. Resolve support, decline a renewal or approve a reviewed period. A pending renewal blocks a separate grant for that business. Use **Review renewal** from the business to open its queue. Owners see replies in the app. No email or payment is sent.
- **Access history** compares each term with the preceding term, including the actor ID, timestamp and reason. A renewal links to its request ID. Expiry applies even before the worker records it. Stale changes require a refresh. If the response is interrupted, retry the same confirmation or check the history before starting a different change.

## Verify locally

Use a local test cluster with the documented roles and Chrome. The browser scripts serve the built web app. Run each separately so the staff test has its own database and browser.

~~~powershell
npm.cmd --prefix apps/web run build
Set-Location services/core
uv run --locked pytest -q tests/test_platform.py tests/test_signup.py tests/test_access.py
$env:PYTHONPATH = (Resolve-Path tests).Path
uv run --locked --with playwright==1.56.0 pytest -q --tb=short --show-capture=no ../../apps/web/browser_admin.py
uv run --locked --with playwright==1.56.0 pytest -q --tb=short --show-capture=no ../../apps/web/browser_signup.py
uv run --locked --with playwright==1.56.0 pytest -q --tb=short --show-capture=no ../../apps/web/browser_security.py
~~~

## Historical 0021 rollback

For this build use [the current release procedure](../../../infra/RELEASE.md#stop-and-roll-back). The instructions below apply only to the old 0021 image.

Stop writes and workers first. Prefer a forward fix. With matching older builds available, `uv run --directory services/core --locked alembic downgrade 0020` removes the new request function and restores the previous queue permission. This preserves recorded terms and decisions. The earlier queue cannot grant new custom renewals.

Returning to 0019 also removes the directory and direct change guards. Use `uv run --directory services/core --locked alembic downgrade 0019` only if the role audit is empty. A populated audit blocks this downgrade. Preserve the database and use a forward fix or an approved, tested restore with reconciliation. Verify the schema and matching application versions before resuming writes.
