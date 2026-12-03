"""Probe the own-domain mail Worker before a run."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "automation"))

from own_domain_mail import (  # noqa: E402
    OwnMailError,
    _request,
    create_temp_email,
    get_latest_message,
    release_inbox,
)


def main():
    try:
        health = _request("GET", "/health")
        print(f"health: {health}")
        address = create_temp_email()
        print(f"address: {address}")
        message = get_latest_message(address)
        print(f"initial inbox: {'message' if message else 'empty'}")
        if not release_inbox(address):
            print("::warning::inbox delete did not confirm")
        else:
            print("delete: ok")
        return 0
    except OwnMailError as error:
        print(f"::error::Own-domain mail check failed: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
