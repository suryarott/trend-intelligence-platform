"""One-time helper: turns the OAuth 'Desktop app' client_secret_*.json
you downloaded from Google Cloud Console into a refresh token for
KEYWORD_PLANNER_REFRESH_TOKEN (app/connectors/keyword_planner.py).

Why this is a separate script you run yourself, once, on your own
machine — not something the ingestion-engine service or this session
does for you: it opens a real browser window, you log into your own
Google account there, and you click "Allow" yourself. That consent step
has to be a real human (you) approving real account access; nothing here
automates or bypasses it.

Usage (run this locally, not inside Docker — it needs a real browser on
the same machine):

    python -m pip install google-auth-oauthlib
    python scripts/generate_google_ads_refresh_token.py "C:\\path\\to\\client_secret_....json"

What happens: a browser tab opens on Google's own consent screen asking
you to approve "Ads API access" (the `https://www.googleapis.com/auth/adwords`
scope) for the account you log in with — use whichever Google account is
the *manager* of your Google Ads MCC account, not just any Google login.
After you click Allow, this script prints a refresh token to the
console. Put that value in apps/ingestion-engine/.env as
KEYWORD_PLANNER_REFRESH_TOKEN — it does not expire (unless you revoke
access or don't use it for 6 months), so this is a one-time step.
"""

from __future__ import annotations

import sys

SCOPES = ["https://www.googleapis.com/auth/adwords"]


def main() -> None:
    if len(sys.argv) != 2:
        print(f"Usage: python {sys.argv[0]} <path-to-client_secret-json>")
        raise SystemExit(1)

    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(sys.argv[1], scopes=SCOPES)
    # prompt="consent" forces Google to hand back a refresh token even if
    # this Google account has authorized this same OAuth client before —
    # without it, a repeat run can silently return no refresh token at
    # all (Google only issues one on a account's *first* consent unless
    # forced), which is a confusing failure mode for a script meant to be
    # run exactly once.
    credentials = flow.run_local_server(port=0, prompt="consent", access_type="offline")

    print()
    print("Refresh token (put this in apps/ingestion-engine/.env as KEYWORD_PLANNER_REFRESH_TOKEN):")
    print(credentials.refresh_token)


if __name__ == "__main__":
    main()
