"""Fail fast when the NoneCap key has no credits left."""

import json
import os
import sys
import urllib.error
import urllib.request

ME_URL = "https://api.nonecap.com/v1/me"


def main():
    key = (os.environ.get("LUNA_NONECAP_API_KEY") or "").strip()
    if not key:
        print("::error::LUNA_NONECAP_API_KEY is empty.")
        return 1

    request = urllib.request.Request(
        ME_URL,
        headers={
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "User-Agent": "LUNA-Token-Gen/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        print(f"::error::NoneCap /v1/me failed (HTTP {error.code}): {detail[:300]}")
        return 1
    except urllib.error.URLError as error:
        print(f"::error::NoneCap /v1/me unreachable: {error.reason}")
        return 1

    credits = int(payload.get("credits_balance") or 0)
    plan = payload.get("plan") or {}
    remaining = plan.get("remaining_today")
    print(f"credits_balance={credits} plan_remaining_today={remaining}")

    if credits < 1 and not (isinstance(remaining, int) and remaining > 0):
        print("::error::NoneCap has no credits left. Top up at dashboard.nonecap.com/billing.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
