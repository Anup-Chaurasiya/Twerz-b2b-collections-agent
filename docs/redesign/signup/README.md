# Owner registration and trial access

See [Phase 4 private administration](ADMIN.md) for current staff setup, verification and migration to 0021. [Phase 3](ONBOARDING.md) covers the owner journey.

### Local and managed login

The old screenshots predate removal of the fictional dashboard. The normal login page requires managed identity. With local identity explicitly enabled, use /login?local=1 for the test picker or /signup?local=1 with signup enabled. Use synthetic records only. A new workspace opens with import guidance and a blank template. Full policy documents remain a release dependency.

The email form posts to the same-origin login route. The server forwards the address as an OIDC login_hint in the managed authorization URL. Treat that URL as sensitive and exclude it from logs and analytics. The provider may prompt again. Verify the hint, code delivery, cancellation and recovery with the test issuer before rollout. The hint does not grant access. No new migration or configuration is needed for this change. Release the API before the web build. To roll back this design, restore the previous web build first, then the matching API if needed.

## Local checks

Use only the local synthetic PostgreSQL cluster described in [Access](../../ACCESS.md). Migrate it before starting the new API. The Vite app uses the existing API proxy. For local interactive testing, set TWERZ_PUBLIC_SIGNUP=true and TWERZ_LOCAL_IDENTITY=true in the API process. Local fixtures simulate verified identity and the second factor. They never contact Google or deliver codes. Use a fresh disposable database for a first trial. Never enable fixture accounts outside local tests.

From the application root in PowerShell, use the following commands. Run each browser test in a separate pytest process so each has fresh owner fixtures. The older review writes its UI-12 screenshots by default. Use temporary output when comparing without updating those files.

```powershell
python -B -m unittest discover -s Twerz-Start/reference -v
python -B Twerz-Start/reference/case.py
uv run --directory services/core --locked ruff check src tests migrations
uv run --directory services/core --locked mypy src tests
uv run --directory services/core --locked pytest -q --tb=short
Set-Location apps/web
npm run generate -- --check
npm run typecheck
npm run lint
npm run build
npm test -- --maxWorkers=3
Set-Location ../../services/core
$env:TWERZ_WELCOME_SHOTS = (Resolve-Path ../../docs/redesign/signup).Path
$env:PYTHONPATH = (Resolve-Path tests).Path
uv run --locked --with playwright==1.56.0 pytest -q --tb=short ../../apps/web/browser_signup.py
```

## Direct sign-in

Follow the [current Google setup and transfer guide](AUTH-SETUP.md) for 0023.

## Administration and data protection

The first owner registration starts 336 hours of access on successful creation. Registration uses the issuer and subject as the account key and also checks normalized verified email across methods. Separate unrelated accounts with distinct emails cannot reliably be deduplicated. Existing owner memberships count as existing businesses. Further registrations are pending until approved. Team invitations do not consume a trial. Legacy businesses retain existing access and are outside the new term list.

Use the [private staff command](ADMIN.md#grant-and-revoke-staff-access) with the verified issuer and subject. Only a dedicated staff identity can receive the role through that command. No default staff account exists.

Review the business ID, choose a 14-day trial approval, extend a trial to a custom date or activate for calendar months or a custom date. Presets extend from the later of now and the prior expiry. A custom last active day ends at the following midnight in India. The server rejects shortening and outdated versions. Access terms, audit and outbox are recorded together. An expired workspace remains readable, including the dashboard and eligible reports. New exports, proof tickets, invites, operational changes and background publication pause. Existing file retention and cleanup rules continue. The worker records expiry even when nobody signs in. Access checks do not depend on that job. No checkout or payment dependency is included.

## Historical migration and rollback for 0017 only

For the current release follow [0021](ADMIN.md).

Back up and verify restoration before rollout. Confirm managed factor claims first. Stop old writers and workers, run `uv run --directory services/core --locked alembic upgrade head` against the approved database and verify revision 0017. The migration invalidates old MFA sessions because they lack factor evidence. Start matching API, web and worker versions together. Confirm registration, selection, expiry, audit and support in an isolated environment.

Disable PUBLIC_SIGNUP and restart the API to stop new registrations while retaining access enforcement. Before any new registration or platform grant, a coordinated rollback can use `alembic downgrade 0016` and the prior builds. After data exists the downgrade refuses to discard it. Keep controls running and fix forward, or rehearse a controlled restore and reconcile subsequent records before reopening. Do not use a legacy API against active access terms.
