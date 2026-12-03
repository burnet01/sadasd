"""Probe CyberTemp before a run so a blocked IP/key fails fast with detail."""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "automation"))

from cybertemp_client import CyberTempError, _request, get_discord_domains  # noqa: E402


def main():
    try:
        plan = _request("GET", "/getPlan")
        print(f"plan: {json.dumps(plan)[:200]}")
        domains = get_discord_domains()
        print(f"discord domains ({len(domains)}): {', '.join(domains[:10])}")
        return 0
    except CyberTempError as error:
        print(f"::error::CyberTemp check failed: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
