# UI-03 · Access and first session

28 December 2026. A returning owner now opens Today instead of the invitation form. Account, business switching, invitations and sign-out are at `/account`. The screenshots show the production web build in Chrome with synthetic responses.

| Screen | Desktop 1366 × 768 | Phone 360 × 780 |
| --- | --- | --- |
| Managed sign-in | [Before](before-login-desktop.png) / [Focus](login-desktop.png) | [Before](before-login-phone.png) / [Focus](login-phone.png) |
| Local test sign-in | [Desktop](local-desktop.png) | [Phone](local-phone.png) |
| Invitation | [Desktop](join-desktop.png) | [Phone](join-phone.png) |
| Business selection | [Desktop](choose-desktop.png) | [Phone](choose-phone.png) |
| Empty Today | [Before](before-first-desktop.png) / [Focus](first-desktop.png) | [Before](before-first-phone.png) / [Focus](first-phone.png) |
| Optional sample | [Desktop](sample-desktop.png) | [Phone](sample-phone.png) |
| Account | [Desktop](account-desktop.png) | [Phone](account-phone.png) |

## Walkthrough

1. Open an invoice link while signed out. After sign-in, confirm the business if there are several. With a single membership, the app submits that choice and verifies it with the server. A missing membership leads to invitation acceptance. First owners can enter the business name and preferred language.
2. Open Today with empty books. Owners and operators can review the eight required fields and choose **Import invoices** to open the existing CSV upload at `/imports`. Viewers see who can import. A failed request, a missing buyer or a quiet day with existing invoices does not start setup.
3. Choose **View sample**, then **Check total**. The three fictional invoices total ₹3,50,000 on 14 Dec 2026. The walkthrough has no upload, confirmation or write path. Escape returns focus to **View sample**.
4. Open Account from the rail or More. Start a teammate invitation and switch businesses in a second tab. The draft disappears. Signing out returns both tabs to sign-in.

## Session boundaries

The managed callback returns to `/`. A single-use entry in session storage keeps an allowlisted route, the bank preview flag when relevant and a five-minute expiry. It excludes other query parameters, credentials, business selection and financial values. If storage is blocked or the route expires, the app uses the normal entry flow.

Only the server session supplies memberships and roles. Tabs pass a refresh signal and fetch their own session. A signal removes the previous workspace during the check. A different session, role or selected business gets a new query cache and fresh form state. An expired cookie triggers a check for the available sign-in methods. A denied session shows recovery without business content.

## Local verification

Run from the application root with `services/core/.venv/Scripts` first on PATH.

~~~powershell
python -B -m unittest discover -s Twerz-Start/reference -v
python -B Twerz-Start/reference/case.py
npm.cmd --prefix apps/web run typecheck
npm.cmd --prefix apps/web run lint
npm.cmd --prefix apps/web test
npm.cmd --prefix apps/web run build
~~~

All six commands passed. The 51 web tests include session expiry, disabled login, managed and local sign-in, selection mismatch, role denial, invitation recovery, delayed session checks, sign-out and onboarding. The 10 reference tests passed and the example returned 24000000 then 14000000 paise with zero shortfall.

Chrome checked sign-in, invitation, selection, Account, onboarding and the sample at 360, 390, 768, 1366 and 1440 CSS pixels. No horizontal page overflow appeared. The phone check caught a hidden wordmark, fixed by scoping the rule to the navigation rail. The [200% CSS zoom check](zoom.png) used a 1366 × 768 viewport.

The browser walkthrough covered a simulated managed redirect to an invoice, two tabs switching businesses and signing out, a rejected invitation, Today retry and offline states, sample focus return and reaching the file input. The local Playwright Core scripts in `apps/web/node_modules/ui01-check` are ignored and absent from fresh checkouts. They intercepted requests and used synthetic responses for all writes.

Live identity redirects, real cookies, PostgreSQL integration, native browser zoom, screen readers and human usability remain unverified. No deployment or pilot approval is implied.

## Rollback

Restore the UI-02 web build. For a source rollback, reverse only UI-03 changes in routing, Frame, Access, Today, session expiry handling in Books, Bank and Results, styles and tests. Remove the UI-03 FirstVisit component, its stylesheet, session helper and Session tests together. Keep the earlier Focus changes. No configuration, dependency, schema or database change is needed.
