"""Build a LUNA runner config for GitHub Actions from env vars.

Secrets stay in the runner temp dir (LUNA_CONFIG_FILE), never in the workspace.
"""

import json
import os
import sys


def env_bool(name, default=False):
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def fail(message):
    print(f"::error::{message}")
    raise SystemExit(1)


def main():
    provider = (os.environ.get("INPUT_CAPTCHA_PROVIDER") or "NoneCap").strip()
    if provider.lower() not in ("nonecap", "nopecha"):
        fail(f"Unknown captcha provider: {provider}")

    method = (os.environ.get("INPUT_REGISTRATION_METHOD") or "browser").strip().lower()
    if method not in ("browser", "api"):
        fail(f"Unknown registration method: {method}")
    if method == "api" and provider.lower() != "nonecap":
        fail("API registration requires NoneCap (it needs API hCaptcha tokens, not a browser extension).")

    key_name = "LUNA_NONECAP_API_KEY" if provider.lower() == "nonecap" else "LUNA_NOPECHA_API_KEY"
    if not (os.environ.get(key_name) or "").strip():
        fail(f"{provider} is selected but the {key_name} secret is empty.")

    try:
        token_count = int(os.environ.get("INPUT_TOKEN_COUNT") or "1")
    except ValueError:
        fail("token_count must be a number.")
    token_count = max(1, min(token_count, 20))

    try:
        thread_count = int(os.environ.get("INPUT_THREAD_COUNT") or "1")
    except ValueError:
        thread_count = 1
    thread_count = max(1, min(thread_count, 8))

    proxies_enabled = env_bool("INPUT_PROXIES_ENABLED")
    proxy_list = (os.environ.get("PROXY_LIST") or "").strip()
    if proxies_enabled and not proxy_list:
        fail("proxies_enabled is on but the PROXY_LIST secret is empty.")
    if thread_count > 1 and not proxies_enabled:
        print("::warning::thread_count > 1 without proxies; the runner will fall back to one browser.")

    config = {
        "browser": "Chrome",
        "registrationMethod": method,
        "tokenCount": token_count,
        "generateInfinite": False,
        "threadCount": thread_count,
        "waitEnabled": False,
        "waitTime": 5,
        "emailProvider": "Use Built-In LUNA API",
        "verifyToken": env_bool("INPUT_VERIFY_EMAIL", True),
        "emailVerifyMethod": "browser",
        "phoneVerificationEnabled": False,
        "captchaEnabled": True,
        "captchaProvider": "NoneCap" if provider.lower() == "nonecap" else "NopeCHA",
        "captchaApiKey": "",
        "usernameMethod": "Generate Random String",
        "saveEmail": True,
        "savePassword": True,
        "saveToken": True,
        "saveFingerprint": False,
        "proxiesEnabled": proxies_enabled,
        "proxyList": proxy_list,
        "tokenOutputPath": os.environ.get("TOKEN_OUTPUT") or "tokens.txt",
    }

    path = os.environ.get("LUNA_CONFIG_FILE")
    if not path:
        fail("LUNA_CONFIG_FILE is not set.")

    with open(path, "w", encoding="utf-8") as handle:
        json.dump(config, handle, indent=2)

    print(f"Wrote config to {path}")
    print(f"  tokens={token_count} threads={thread_count} method={method} "
          f"provider={config['captchaProvider']} proxies={proxies_enabled} "
          f"verify_email={config['verifyToken']}")


if __name__ == "__main__":
    sys.exit(main())
