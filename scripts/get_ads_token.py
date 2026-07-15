#!/usr/bin/env python3
"""One-time helper: turn an Ads LWA client id/secret into a refresh token + profile id.

The recipient never hand-builds an OAuth URL. This script:
  1. reads ADS_LWA_CLIENT_ID / ADS_LWA_CLIENT_SECRET from the environment,
  2. opens the Amazon consent URL in the browser,
  3. runs a tiny localhost server to catch the ?code=... redirect,
  4. exchanges the code for a refresh token,
  5. calls GET /v2/profiles and prints the refresh token + profile id to paste
     into Railway.

Secrets print to the recipient's own terminal only — never to server logs.

Run locally:  python scripts/get_ads_token.py
"""

from __future__ import annotations

import http.server
import os
import sys
import threading
import urllib.parse
import webbrowser

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

from amazon_seller_mcp.shared.config import ADS_HOSTS, Region  # noqa: E402
from amazon_seller_mcp.shared.lwa import exchange_authorization_code  # noqa: E402

REDIRECT_HOST = "127.0.0.1"
REDIRECT_PORT = 8765
REDIRECT_URI = f"http://{REDIRECT_HOST}:{REDIRECT_PORT}/callback"
SCOPE = "advertising::campaign_management"
CONSENT_BASE = "https://www.amazon.com/ap/oa"

_result: dict[str, str] = {}


class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/callback":
            self.send_response(404)
            self.end_headers()
            return
        params = urllib.parse.parse_qs(parsed.query)
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        if "code" in params:
            _result["code"] = params["code"][0]
            self.wfile.write(b"<h2>Authorized. You can close this tab and return to the terminal.</h2>")
        else:
            _result["error"] = params.get("error_description", ["unknown error"])[0]
            self.wfile.write(b"<h2>Authorization failed. Check the terminal.</h2>")

    def log_message(self, *_args):  # silence the default stderr logging
        pass


def _consent_url(client_id: str) -> str:
    query = urllib.parse.urlencode({
        "client_id": client_id,
        "scope": SCOPE,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
    })
    return f"{CONSENT_BASE}?{query}"


def main() -> int:
    client_id = os.environ.get("ADS_LWA_CLIENT_ID", "").strip()
    client_secret = os.environ.get("ADS_LWA_CLIENT_SECRET", "").strip()
    region = Region((os.environ.get("ADS_REGION", "na")).strip().lower())

    if not client_id or not client_secret:
        print("Set ADS_LWA_CLIENT_ID and ADS_LWA_CLIENT_SECRET first "
              "(from your Login with Amazon security profile at developer.amazon.com).")
        return 1

    print("IMPORTANT: add this exact redirect URL to your LWA security profile's")
    print(f"Allowed Return URLs, or Amazon will reject the login:\n    {REDIRECT_URI}\n")

    server = http.server.HTTPServer((REDIRECT_HOST, REDIRECT_PORT), _CallbackHandler)
    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()

    url = _consent_url(client_id)
    print("Opening the Amazon consent page in your browser...")
    print(f"If it doesn't open, paste this URL manually:\n    {url}\n")
    webbrowser.open(url)

    thread.join(timeout=300)
    server.server_close()

    if "error" in _result:
        print(f"Authorization failed: {_result['error']}")
        return 1
    if "code" not in _result:
        print("Timed out waiting for authorization. Re-run and complete the login within 5 minutes.")
        return 1

    print("Exchanging authorization code for tokens...")
    tokens = exchange_authorization_code(
        client_id=client_id,
        client_secret=client_secret,
        code=_result["code"],
        redirect_uri=REDIRECT_URI,
    )
    refresh_token = tokens["refresh_token"]

    # Fetch the advertising profile id.
    ads_host = ADS_HOSTS[region]
    resp = httpx.get(
        f"{ads_host}/v2/profiles",
        headers={
            "Authorization": f"Bearer {tokens['access_token']}",
            "Amazon-Advertising-API-ClientId": client_id,
        },
        timeout=30,
    )
    resp.raise_for_status()
    profiles = resp.json()

    print("\n" + "=" * 60)
    print("SUCCESS. Paste these into Railway (they are secrets):\n")
    print(f"ADS_REFRESH_TOKEN={refresh_token}")
    if profiles:
        print("\nAvailable advertising profiles:")
        for p in profiles:
            acct = p.get("accountInfo", {})
            print(f"  ADS_PROFILE_ID={p.get('profileId')}   "
                  f"({acct.get('name', '?')} / {acct.get('marketplaceStringId', '?')} / "
                  f"{p.get('countryCode', '?')})")
        print("\nPick the profile that matches your marketplace and use its ADS_PROFILE_ID.")
    else:
        print("No advertising profiles found for this account/region — "
              "confirm the account has an Ads console set up.")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
