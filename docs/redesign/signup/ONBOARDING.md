# Business onboarding and trials

This build uses the existing [identity configuration](AUTH-SETUP.md). No new provider, payment service or outbound notification is required. Keep public signup disabled until the managed identity setup is verified. Use synthetic fixtures for development.

## Owner journey

1. With public signup enabled, a verified customer without memberships reaches **Set up your business**. Returning members go to their workspace or picker. For another workspace use **Account → Create a business**. Enter the name and preferred language and choose **Review details**.
2. Review checks only businesses the signed-in owner can access. Case and repeated whitespace are ignored. Open a match using its short ID, or confirm a separate workspace. The server checks the full set of matching IDs under a lock. A changed set requires another review. A retry with the original registration ID and details returns the same business.
3. Successful creation starts 336 hours for the first eligible owner. Prior ownership or an automatic trial on the same normalized verified email prevents another automatic trial. The check runs again at creation. Distinct identities with unrelated addresses cannot be linked by a name match. Team invitations do not use up a trial.
4. On **Today**, download the blank invoice template or import your CSV. Review the opening total before confirming. **Skip for now** hides setup until **Resume setup** on this browser for this business. If storage is blocked the choice lasts only while mounted. The checklist is shown to active owners while the buyer list is empty.
5. Use **Account** to switch businesses or accept an invitation. An invitee without a workspace can open **Have an invitation?** or go directly to `/join`. Only invited first owners check the new business box. Confirm the short ID for similarly named businesses. Switching clears unsaved work. Only the intended verified account can use a valid invitation, once.

## Renewal and support

Owners of registered workspaces use **Account → Renewal and support**. Existing invitation-only businesses retain their previous access model. The access banner shows expiry in IST. Pending and expired owners can submit and read requests while operational changes stay blocked. Only one renewal can be pending per business. Keep sensitive information out of free text.

A verified platform administrator opens **/admin → Requests** and checks the ID and current expiry. Resolve a support question, decline a renewal or approve a preset or custom term. The [Phase 4 panel](ADMIN.md) directs pending renewals to the request queue. It commits the decision, term, audit and outbox together. A stale approval requires review.

Owners can refresh the list to read the final reply. Reload the workspace to refresh access after approval. A follow-up needs a new request. These actions send no email and collect no payment.

## Historical upgrade and rollback for 0019

Use the [Phase 4 upgrade guide](ADMIN.md) for current builds.

Back up the database and verify restore before upgrading. Stop the previous API and workers. Apply the existing role setup in [Access](../../ACCESS.md) for a fresh cluster. From the application root run:

```powershell
uv run --directory services/core --locked alembic upgrade 0019
uv run --directory services/core --locked alembic current
```

Verify head **0019** before restarting matching API, worker and web builds. The migration restricts the original registration function and adds private request storage. It leaves existing terms and memberships intact.

With writes stopped and an empty request table, run `uv run --directory services/core --locked alembic downgrade 0018` and restore the matching 0018 builds. Downgrade refuses to discard requests. With request history, preserve the database and use a forward fix or an approved restore with reconciliation of changes since backup.

## Local verification

Build the web application first. From `services/core` use the local synthetic PostgreSQL cluster and installed Chrome. Tests create and remove disposable databases.

```powershell
uv run --locked pytest -q tests/test_signup.py tests/test_access.py
$env:PYTHONPATH = (Resolve-Path tests).Path
uv run --locked --with playwright==1.56.0 pytest -q ../../apps/web/browser_signup.py ../../apps/web/browser_security.py tests/browser_imports.py
```
