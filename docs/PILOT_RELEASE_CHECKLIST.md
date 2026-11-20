# Pilot release checklist

Written 2026-10-24. What stands between today's code and pilot brands using the app. Everything not listed here is
built and running, or tracked in TECHNICAL_GAPS.md and PILOT_RUNBOOK.md.

> **Updated 2026-10-25** from `docs/PILOT_READINESS_REPORT.md`. Section 1 is done: the server and the web app run `main`
> (migration 0090), the images carry no `.env` and run as `app`. The session secret is no longer the code default (it was until
> 2026-10-25). Best Sellers is on and `RESEND_API_KEY` / `EMAIL_FROM_ADDRESS` are set. **Section 2 (Clerk production) is still open.**

## 1. Deploy what is built (owner says "push and deploy") — done

Local commits since the last deploy (05dbb32), all tested (API 831 passed, web 235 passed):

| Commit | What |
|---|---|
| 0e0eb86 | Buy list per supplier (migration 0082) |
| 5a53b9f | Amazon rank of the client's own listings |
| e942c2e | Menu regrouped, sibling pages as tabs |
| 7c25d3b | Collectors follow the industries clients chose; admin trend count |
| ede1ada | Trends page easier to read |
| 5030c42 | Images carry no `.env` and run as a normal user |
| 6494948 | IGNORE trends hidden on Product Opportunities |
| de3c4de | Accuracy record (admin and Monday email) |
| 4ec0c0d | Team invites (migration 0083) |

After the deploy, check on the server: every container up; `docker exec <api container> test -e /app/.env` fails (no copy
of the keys in the image); `docker exec <api container> whoami` says `app`; the beat containers are writing their schedule.

## 2. Sign-in on a production Clerk instance (owner, blocking)

The live site signs in through a Clerk **development** instance (`relaxing-impala-1613.clerk.accounts.dev`; the sign-in
box shows "Development mode"). Clerk caps a development instance at 100 users and does not support it for live use.

1. In the Clerk dashboard, create the **production** instance for the application, with the domain `trendintel.org`.
2. Add the DNS records Clerk lists (CNAMEs such as `clerk.trendintel.org`) at the domain's DNS host, and wait for Clerk to
   show them verified.
3. Google sign-in: production needs your own Google OAuth client. Create one in Google Cloud (authorised redirect URI as
   Clerk shows it) and paste its ID and secret into Clerk's Google settings.
4. Vercel (web app): set `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` (`pk_live_…`) and `CLERK_SECRET_KEY` (`sk_live_…`) for
   Production, and redeploy.
5. Server `apps/api/.env`: set `CLERK_ISSUER` to the production instance's issuer (the Frontend API URL) and
   `CLERK_SECRET_KEY` to `sk_live_…`, then run the deploy script (env changes need a recreate).
6. Sign-in identities are per instance, so accounts made on the development instance do not carry over: those users sign
   up again on production. Today that is only the team's own test accounts.

**Steps 4 and 5 as one script (prepared 2026-11-19, not run).** Once steps 1 to 3 are done, the owner hands over the
`pk_live_…` key, the `sk_live_…` key, the issuer (the production Frontend API URL, e.g. `https://clerk.trendintel.org`) and a
Vercel token, and Claude runs, from its own machine:

```bash
CLERK_PK=pk_live_... CLERK_SK=sk_live_... CLERK_ISSUER=https://clerk.trendintel.org VERCEL_TOKEN=... \
  bash infra/clerk_production_switch.sh
```

It (1) checks the issuer publishes its signing keys; (2) on the server sets `CLERK_SECRET_KEY` and `CLERK_ISSUER` in
`apps/api/.env` (US) and `apps/api/.env.in` (India), keeping each old file as `*.before-clerk-live`; (3) runs `infra/deploy.sh`
and waits for `== done`; (4) sets `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` and `CLERK_SECRET_KEY` for Production in the Vercel projects
`trend-intelligence-platform-5bvx` (US) and `-mkbi` (India) and redeploys each; (5) checks both APIs' `/health` and that both sign-in
pages serve the live key. Add `VERCEL_TEAM_ID=…` when the projects belong to a team; override `VERCEL_PROJECTS` if the names differ.
Then by hand, in a private window on app.trendintel.org and in.trendintel.org: no "Development mode" on the sign-in box, sign up,
sign in by email and Google, the workspace loads; recreate the platform admin accounts (the script prints the two commands).
The secret key passes through an SSM command, so it stays in that command's history in the AWS account for 30 days.
Rollback: copy the `*.before-clerk-live` files back and deploy; put the development keys back in Vercel and redeploy.

## 3. Owner decisions that shape the first weeks

- Pilot categories and brands: the collectors now follow the industries each client picks at onboarding, so this is
  mostly "which brands do we onboard first".
- Best Sellers collector: on or off (about $2 a week). **On** since before 2026-10-25 (`AMAZON_BESTSELLERS_ENABLED=true`, Admin switch on).
- Google rank tracking (paid half of rank tracking): yes or no (about $0.04 a week for 60 phrases).
- Email: confirm `RESEND_API_KEY` and `EMAIL_FROM_ADDRESS` are set on the server, so invites and the Monday email are
  sent (invites still work without it: the admin copies the link). **Both set** (checked 2026-10-25); admin alert emails are delivered.
  `WEB_APP_URL=https://app.trendintel.org` set the same day, so links in the digest and alert emails no longer point to localhost.

## 4. Onboarding a brand (PILOT_RUNBOOK.md §2)

Brand admin signs up → onboarding (industries, market, price position) → uploads the catalogue (supplier, stock, lead
time and MOQ columns make the buy list work) → invites colleagues from Team → the first analysis runs on upload.
