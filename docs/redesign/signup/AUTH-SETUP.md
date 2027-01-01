# Direct Google sign-in and work email

This build requires **0028**. Direct Google sign-in and optional work-email codes provide separate primary identities. Auth0 is limited to local proof of a legacy account. Twerz owns second factors, sessions, memberships and trials. Keep secrets, codes, QR images and callback queries out of logs, screenshots, source control and chat.

## 1. Configure Google Cloud

1. Select the Twerz development project in [Google Cloud](https://console.cloud.google.com/). Keep development separate from the landing site and production. Make a new client so the previous client remains available during transfers.
2. Under **Google Auth Platform → Branding**, choose **Get started** if prompted. Enter Twerz, a support email and developer contact. Supply verified domains and privacy and terms links before public release.
3. Under **Audience**, choose **External** for users outside your own organization. Keep development in Testing and add the approved test addresses under **Test users**.
4. Under **Data Access**, use only `openid` and `https://www.googleapis.com/auth/userinfo.email`. The server requests `openid email`. Sign-in needs no Gmail or Drive permissions.
5. Open **Clients → Create client → Web application**. Name it **Twerz Direct Dev**. Leave JavaScript origins blank for this server flow. Add this exact **Authorized redirect URI** without a final slash.

   ```text
   http://localhost:5174/api/v1/auth/google/callback
   ```

6. Save the Google web client ID and secret privately while visible. Only the API needs them. Never put credentials in a Vite variable or commit a downloaded credentials file.

The browser uses localhost on 5174. Vite proxies the callback to port 8001. The isolated database uses 55433. Keep a separate browser profile from the original stack on 5173 because localhost cookies span ports.

Google references cover [consent and test users](https://developers.google.com/workspace/guides/configure-oauth-consent), [web clients](https://developers.google.com/workspace/guides/create-credentials), [server redirects](https://developers.google.com/identity/protocols/oauth2/web-server) and [email authority](https://developers.google.com/identity/gsi/web/guides/verify-google-id-token).

## Local transfer from Auth0 to work email

Use this once if your email code succeeds but Twerz reports an earlier account. The transfer keeps the same user, business access and enrolled factor. It replaces the previous sign-in method and revokes old sessions. Only proceed if you intend to move this account. A new email address creates a separate account.

1. Keep the frontend on 5174 running. Have the original Auth0 tenant issuer, regular web application client ID and secret, existing factor encryption key and enrolled device ready. Confirm the original app allows `http://localhost:5174/api/v1/callback`. Use the original tenant domain ending in `.auth0.com/`. Custom domains require the original deployment.
2. In PowerShell at the application root run `powershell.exe -NoProfile -File .\scripts\auth-dev.ps1 -LegacyProof`. Enter the original credentials privately. When prompted, stop the API on 8001 in its own terminal, then press Enter in the new one. Open [login](http://localhost:5174/login) in a private window, choose **Continue to sign in**, authenticate through Auth0 and verify the existing passkey or authenticator. Stay signed in.
3. After independently verifying ownership, the local operator runs `powershell.exe -NoProfile -File .\scripts\auth-dev.ps1 -IssueTransfer` in another terminal within ten minutes. Enter the exact original issuer, original Auth0 user ID (subject from the Auth0 user profile) and verified email. Type `transfer` only after checking the target. Keep the resulting single-use code private.
4. Run `powershell.exe -NoProfile -File .\scripts\auth-dev.ps1 -Gmail -Transfer`. Enter the Gmail sender, app password, direct Google web credentials and unchanged factor key. Stop the proof API with Ctrl+C when prompted and press Enter. Use a separate browser profile with no previous session. At [login](http://localhost:5174/login) request a new email code. Expand **Move an existing email account**, enter the transfer code and six-digit email code in their respective fields, then choose **Verify email**. Complete the original second factor. Verify the correct workspace.
5. Restart with only `-Gmail`. Use work email for subsequent logins. If proof or a ticket expires, repeat the verified process. If the original factor or provider is unavailable, stop and arrange verified recovery. An email code alone cannot recover a previous account.

## 2. Choose the account before stopping the previous API

For a fresh test, choose a Gmail or Google Workspace address never used on this database and continue to step 3. Google accounts backed by third-party inboxes without a Workspace domain need work-email verification. Email and Google are distinct methods. Return with the original method.

For an existing account, complete a transfer before retiring the old deployment. A matching email alone never grants access. A prior account with no registration or session history may be undetectable by email, so inventory existing accounts privately before rollout.

1. Prepare the new Google client first. Complete a fresh sign-in with the previous application and its existing second factor. Keep the session active and do not sign out. For a development API still running on 8001, complete this step before pressing Ctrl+C.
2. After independently verifying the account, an authorized operator runs these commands in a private terminal from the repository root against the current 0028 database. Enter the exact former issuer including its trailing slash, previous provider user ID and verified address. Never guess an ID from an address. The single-use transfer code appears once and expires within ten minutes.

   ```powershell
   $env:TWERZ_DB_PORT = '55433'
   $env:TWERZ_DB_HOST = '127.0.0.1'
   $env:TWERZ_ENV = 'local'
   $env:TWERZ_DB_NAME = 'twerz_local'
   Push-Location services/core
   & .venv/Scripts/python.exe -m twerz.account_transfer
   Pop-Location
   ```

3. Start the new API as below with the extra switch `-Transfer`. Open **/login → Move an existing account** in a separate browser profile. Supply the private code, choose the same Google address and verify the original passkey or authenticator. For work-email transfers enable email too and use the optional migration field during email code verification.
4. The provider key changes only after verification. The user retains the same UUID, memberships, roles, trial history and factor handle. The transaction revokes previous sessions and records transfer history and an outbox entry. Verify the correct business, expiry and invoices, sign out and return. Restart without transfer mode when done.
5. Stop if the target account exists, the previous session expired or the factor is missing. Reissue only with fresh proof. Keep an isolated previous release available for outstanding transfers. Lost credentials or an unavailable legacy deployment require separately verified recovery. No self-service override exists.

## 3. Start the new API

Stop the previous local API on 8001 with Ctrl+C once any transfer is prepared. Keep the original factor encryption key. Losing it can lock out authenticator users.

```powershell
powershell.exe -NoProfile -File .\scripts\auth-dev.ps1
```

Enter the Google web client ID, Google web client secret and saved factor key. The launcher pins the Google issuer. Start Vite only if needed in a second terminal.

```powershell
npm.cmd --prefix apps/web run dev -- --mode auth-dev
```

Open [signup](http://localhost:5174/signup) for new accounts or [login](http://localhost:5174/login) for returning accounts. Verify Google and security, create a fictional business, check trial eligibility, import a synthetic CSV, sign out and confirm that the same business returns. Cancel Google once and verify that no session is granted. For redirect errors, compare the exact client and URI.

## Try email locally without credentials

From the application root with Docker running and the web and core development dependencies installed, run

```powershell
powershell.exe -NoProfile -File .\scripts\auth-dev.ps1 -Preview
```

Open [signup](http://localhost:5175/signup) in a separate private window so localhost cookies stay separate from port 5174. Use only `owner@example.test`, choose **Email me a code**, open **Open test inbox** and enter the six digits in the original tab. Finish security setup and create a fictional workspace. Sign out and use [login](http://localhost:5175/login) with the same method and factor. Wait a minute between code requests and refresh the inbox for the latest code.

This is a single-user rehearsal. Anyone on this machine can see the synthetic inbox. Both providers are simulated. Use no real records. Ctrl+C or the two-hour timeout ends the preview and drops its disposable test database on normal shutdown. Discard any temporary authenticator or passkey entry afterward.

## Gmail test on the actual application at port 5174

1. Complete the Google web client and legacy account checks in sections 1 and 2. Have the saved factor key available. Do not regenerate it for an existing database. Use a dedicated approved test sender. Enable Google 2-Step Verification and create a [Google app password](https://myaccount.google.com/apppasswords) named Twerz local. If unavailable, see [Google account restrictions](https://support.google.com/accounts/answer/185833?hl=en) or use another approved SMTP sender below.
2. Leave the existing API and Vite running. In a new private PowerShell terminal at the project root run `powershell.exe -NoProfile -File .\scripts\auth-dev.ps1 -Gmail`. Enter the sender address and its app password. Gmail login is checked over implicit TLS on port 465. No test message is sent. Add `-CheckOnly` to stop after this check. The launcher keeps these settings in the child process for this run.
3. Enter the direct Google Web client ID, client secret and the original saved factor key. The launcher validates configuration format only. When prompted about port 8001, stop the previous API in its terminal with Ctrl+C and press Enter in the new one. Keep the new API running. If Vite is stopped, run `npm.cmd --prefix apps/web run dev -- --mode auth-dev` in another terminal.
4. In a separate private browser window check [the anonymous session](http://localhost:5174/api/v1/session) for `email_enabled: true`, `signup: true` and `managed: true`. Use [signup](http://localhost:5174/signup) with a fresh real inbox you control. Choose **Email me a code**. Check spam for **Twerz sign-in code**. Enter the latest six digits in the original tab within five minutes. Complete passkey or authenticator setup and create a fictional business.
5. Sign out and open [login](http://localhost:5174/login) using the same address and email method. Allow at least one minute between code requests. Verify the new code and the saved factor. Confirm the same business returns. Never share OTPs, factor keys or app passwords. To stop Gmail delivery, stop the API and restart without `-Gmail` or `-Email`. Revoke the test app password in Google when finished.

## Other approved SMTP senders

Email defaults off. For separately approved delivery configure the API process variables `TWERZ_SMTP_HOST`, `TWERZ_SMTP_PORT` (implicit TLS, default 465), `TWERZ_SMTP_USERNAME`, `TWERZ_SMTP_PASSWORD` and `TWERZ_SMTP_SENDER` through a secret manager. Use a verified sender and the launcher's `-Email` switch. Never use the Google client secret as an SMTP password.

Use the same browser for the code. A replacement invalidates the previous code. Codes expire after five minutes or five failed attempts. Requests have a minute of cooldown and hourly mailbox, browser and network limits. Confirm sender policies and proxy address handling before rollout.

For port 5174, restart the current API with `powershell.exe -NoProfile -File .\scripts\auth-dev.ps1 -Email` only after the transfer checks above. The launcher validates sender settings without sending mail. Check that the anonymous session returns `email_enabled: true` before testing delivery. A missing flag indicates an older API. A false flag means delivery is disabled. Restart without `-Email` to turn delivery off. Existing email users will then need email restored to return.

**Forgot your password?** directs work-email users to a fresh code and Google users to Google recovery. There is no stored application password. Lost second factors require separate identity review. A fresh code cannot replace that factor. Follow the [reviewed procedure](#lost-security-device).

## Private operator access

After separate approval, the database operator provisions two distinct logins on a restricted maintenance path. Use no ownership, inheritance, role memberships, superuser, database creation, role creation or RLS bypass. Grant database connection and schema usage only as needed, then grant each login its own function on the intended 0028 database.

```sql
GRANT EXECUTE ON FUNCTION invite_first_owner(text,text) TO twerz_inviter;
GRANT EXECUTE ON FUNCTION approve_recovery(uuid,text,uuid) TO twerz_recovery;
```

Neither role needs table grants. Never grant these functions to application services. The migration creates the functions with public execution revoked. It provisions no operator accounts. Test both grants and denials in isolation. Use a private terminal with no recording, one role at a time, and a protected secret mount outside the checkout. Set `TWERZ_ENV`, matching `TWERZ_DB_NAME`, `TWERZ_DB_HOST=db` and that login's `TWERZ_OPERATOR_PASSWORD`. Hosted connections require the private route and database CA at `/run/tls/db-ca.pem`. Never pass service passwords, provider credentials, keys or the migration password to this terminal. Remove temporary access after the window.

Run `python -m twerz.first_owner` for hosted invitation issuance. The program selects `twerz_inviter`. Local and test issuance still use the existing synthetic administrator setup. The invited owner opens `/join` with the verified address and enters the code privately. It expires in 24 hours. There is no automated invitation delivery. Issuance alone neither creates a workspace nor starts a trial.

## Lost security device

This procedure covers direct Google and work-email customers with an enrolled factor. It excludes legacy transfers and current or former platform staff. Losing primary access requires recovery with the original provider first. Never delete a factor, share a QR image or accept an email match as identity proof.

1. Start with the approved support process. Verify identity and authority independently through the previously agreed business contact. Have a second reviewer confirm the exact existing user UUID and record the decision with a new review UUID in the restricted register. Stop on uncertainty, suspected takeover or missing records. The software cannot perform this human check.
2. With the operator available, the customer signs in again with the original method and opens **Lost your security device?** on the second-factor screen. Match the reference in that verified conversation. It identifies one pending browser sign-in. Never ask for an OTP, password, session cookie or passkey.
3. Using only the recovery login above, run `python -m twerz.factor_recovery`. Enter the verified user UUID, review UUID and current reference at the hidden prompts. Confirm the environment before typing `recover`. Approval revokes existing sessions. It grants no business access. A failed, repeated or expired attempt must be reviewed again.
4. In the original tab choose **Check recovery approval**, then enroll and prove the new passkey or authenticator. Finish within five minutes of primary verification. Cancellation, expiry or a new primary sign-in discards the pending approval and preserves the enrolled method. A replacement commits with its audit event, outbox record and new session. Prior sessions stay revoked.
5. Verify the selected business and current permissions, sign out and return with the replacement method. Confirm the previous session fails, record the result privately and close the review. A role or membership change must never be reversed to complete recovery.

## Connecting twerz.com to app.twerz.com

After approval, point only the app subdomain to the application ingress and provision HTTPS. Serve the SPA and proxy /api/ on that host. Keep cookies host-only. The landing page needs ordinary links to [Sign in](https://app.twerz.com/login) and [Start a trial](https://app.twerz.com/signup). Do not pass leads, email addresses, tokens or session identifiers in those links.

Use these settings in the private pilot profile. Keep public registration off until private verification and rollout approval.

```dotenv
ORIGIN=https://app.twerz.com
ISSUER=https://accounts.google.com
CALLBACK=https://app.twerz.com/api/v1/auth/google/callback
PUBLIC_SIGNUP=false
EMAIL_ENABLED=false
```

Register CALLBACK exactly under **Authorized redirect URIs** on the production Google Web client. The local client uses `http://localhost:5174/api/v1/auth/google/callback`. For a redirect mismatch compare the client ID used by the running API with the client being edited. Check the scheme, host, port, path and absence of a trailing slash. Start a fresh attempt after saving. Keep the former Auth0 redirect while transfers remain possible.

For approved work email set EMAIL_ENABLED=true and supply SMTP_HOST, SMTP_PORT (implicit TLS), SMTP_USERNAME, SMTP_PASSWORD and SMTP_SENDER together. Omit all five when disabled. SUPPORT_EMAIL is optional. Use private environment-specific credentials. Run `python infra/check_release.py --staging <private-staging-file> --pilot <private-pilot-file>` before release. The check validates configuration only.

Test both links in a fresh browser on isolated staging with PUBLIC_SIGNUP=true and approved test accounts. Verify Google consent and callback, email delivery, second factor, one workspace creation, logout, return to the same workspace and lost-device recovery. Verify denied consent and expired codes grant no access. After approval enable PUBLIC_SIGNUP on the app, then check both links again. To pause registration revert PUBLIC_SIGNUP and recreate the API while preserving existing sign-in methods.

## Deployment and rollback

Pin TWERZ_ISSUER to https://accounts.google.com without a trailing slash. Configure TWERZ_ORIGIN, TWERZ_CLIENT_ID, TWERZ_CLIENT_SECRET and TWERZ_FACTOR_KEY separately for each environment. Use a dedicated HTTPS origin, client, callback and database per environment. Keep public signup closed until verified. Release Compose defaults to Google only. Legacy account transfer remains disabled. Database migrations are required. Never log callback queries.

Back up the database and protect the factor key separately before upgrades. Stop writers during release. Run Alembic upgrade head and current --check-heads against the intended database. Revision 0022 adds OTP challenges and 0023 adds transfer records and restricted functions. Revision 0028 adds restricted first-owner issuance, factor recovery and its audit records. Verify 0028 before restarting. Fresh local clusters require the role setup in the root README. Hosted clusters use the [release procedure](../../../infra/RELEASE.md).

Only on an empty disposable database with writers stopped, use `alembic downgrade 0027` with the 0028 migration image and check `alembic current` before restoring the matching 0027 builds. Any recovery history blocks this downgrade. Older downgrades also guard direct factor, transfer and Tally history. Prefer a forward fix on populated databases. Preserve direct access for transferred users. Restore matching database, application and keys only under an approved recovery plan. Keep the previous client until all users and staff have tested continuity, recovery and rollback. Retire old credentials and redirects separately after authorization.
