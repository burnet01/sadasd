"""Send a test message to a fresh Gmail alias and confirm it can be read."""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "automation"))

from gmail_alias_mail import (  # noqa: E402
    GmailAliasError,
    create_temp_email,
    get_latest_message,
    send_test,
)


def main():
    try:
        address = create_temp_email()
        print(f"alias: {address}")
        send_test(address)
        print("sent test message")
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            message = get_latest_message(address)
            if message:
                print(f"received: {message['subject']!r}")
                return 0
            time.sleep(5)
        print("::error::Test message did not arrive within 60s (check spam/IMAP).")
        return 1
    except GmailAliasError as error:
        print(f"::error::Gmail alias check failed: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
