"""Validate saved tokens: auth status, verified flag, guild access."""

import json
import os
import sys
import urllib.error
import urllib.request

API = "https://discord.com/api/v9"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36",
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
}


def get(path, token):
    request = urllib.request.Request(f"{API}{path}", headers={**HEADERS, "Authorization": token})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as error:
        return error.code, None
    except (urllib.error.URLError, json.JSONDecodeError):
        return 0, None


def main():
    path = os.environ.get("TOKEN_OUTPUT") or "tokens.txt"
    if not os.path.isfile(path):
        print("No tokens file to check.")
        return 0

    failures = 0
    for line in open(path, encoding="utf-8-sig", errors="replace"):
        parts = line.strip().lstrip("\ufeff").split(":")
        if len(parts) < 3 or not parts[2].strip():
            continue
        email, token = parts[0], parts[2].strip()
        status, user = get("/users/@me", token)
        guild_status, guilds = get("/users/@me/guilds", token)
        verified = user.get("verified") if isinstance(user, dict) else None
        guild_count = len(guilds) if isinstance(guilds, list) else guilds
        print(
            f"{email} | me={status} verified={verified} "
            f"guilds={guild_status}/{guild_count} token={token[:12]}..."
        )
        if status != 200 or not verified:
            failures += 1

    if failures:
        print(f"::warning::{failures} token(s) failed auth or are unverified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
