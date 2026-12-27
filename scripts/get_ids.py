"""Print the numeric Twitch user IDs for the given logins.

Usage:  python scripts/get_ids.py dtechbot <channel_login>

Needs only TWITCH_CLIENT_ID and TWITCH_CLIENT_SECRET (from .env or the environment;
CLIENT_ID / CLIENT_SECRET are accepted as fallbacks). Uses an app token (client credentials).
Never prints the secret or the token.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


def _env(*names: str) -> str:
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def _post_form(url: str, data: dict[str, str]) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.load(resp)


def main(argv: list[str]) -> int:
    logins = [a.strip().lstrip("@").lower() for a in argv if a.strip()]
    if not logins:
        print("Usage: python scripts/get_ids.py <login> [<login> ...]", file=sys.stderr)
        return 2
    try:
        from dotenv import load_dotenv

        load_dotenv(override=True)
    except ImportError:
        pass

    client_id = _env("TWITCH_CLIENT_ID", "CLIENT_ID")
    client_secret = _env("TWITCH_CLIENT_SECRET", "CLIENT_SECRET")
    if not client_id or not client_secret:
        print("Missing TWITCH_CLIENT_ID / TWITCH_CLIENT_SECRET in .env", file=sys.stderr)
        return 2

    try:
        token = _post_form(
            "https://id.twitch.tv/oauth2/token",
            {"client_id": client_id, "client_secret": client_secret, "grant_type": "client_credentials"},
        )["access_token"]
        query = urllib.parse.urlencode([("login", login) for login in logins[:100]])
        req = urllib.request.Request(
            f"https://api.twitch.tv/helix/users?{query}",
            headers={"Client-Id": client_id, "Authorization": f"Bearer {token}"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            users = json.load(resp)["data"]
    except urllib.error.HTTPError as exc:
        print(f"Twitch API error: HTTP {exc.code} {exc.reason}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, TimeoutError, KeyError) as exc:
        print(f"Request failed: {type(exc).__name__}", file=sys.stderr)
        return 1

    found = {u["login"].lower(): u for u in users}
    status = 0
    for login in logins:
        user = found.get(login)
        if user:
            print(f"{login}: {user['id']}  (display name: {user['display_name']})")
        else:
            print(f"{login}: NOT FOUND (typo, or banned/renamed account)", file=sys.stderr)
            status = 1
    return status


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
