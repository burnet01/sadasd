"""Build a LUNA runner config for GitHub Actions from env vars.

Secrets stay in the runner temp dir (LUNA_CONFIG_FILE), never in the workspace.
"""

import json
import os
import re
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

    email_provider = (os.environ.get("INPUT_EMAIL_PROVIDER") or "Use Built-In LUNA API").strip()
    if email_provider not in ("Use Built-In LUNA API", "CyberTemp", "Own Domain (Cloudflare)", "Gmail Alias"):
        fail(f"Unknown email provider: {email_provider}")
    if email_provider == "CyberTemp" and not (os.environ.get("LUNA_CYBERTEMP_API_KEY") or "").strip():
        fail("CyberTemp is selected but the LUNA_CYBERTEMP_API_KEY secret is empty.")
    if email_provider == "Own Domain (Cloudflare)":
        missing = [
            name
            for name in ("LUNA_OWN_MAIL_BASE_URL", "LUNA_OWN_MAIL_API_KEY", "LUNA_OWN_MAIL_DOMAINS")
            if not (os.environ.get(name) or "").strip()
        ]
        if missing:
            fail(f"Own-domain mail is selected but {', '.join(missing)} is empty.")
    if email_provider == "Gmail Alias":
        missing = [
            name
            for name in ("LUNA_GMAIL_ADDRESS", "LUNA_GMAIL_APP_PASSWORD")
            if not (os.environ.get(name) or "").strip()
        ]
        if missing:
            fail(f"Gmail alias is selected but {', '.join(missing)} is empty.")

    phone_enabled = env_bool("INPUT_PHONE_ENABLED")
    phone_provider = (os.environ.get("INPUT_PHONE_PROVIDER") or "HeroSMS").strip()
    phone_key_name = {
        "HeroSMS": "LUNA_HEROSMS_API_KEY",
        "5sim": "LUNA_5SIM_API_KEY",
        "SMSNitro": "LUNA_SMSNITRO_API_KEY",
    }.get(phone_provider)
    phone_country = (os.environ.get("INPUT_PHONE_COUNTRY") or "US").strip().upper()
    if phone_enabled:
        if not phone_key_name:
            fail(f"Unknown phone provider: {phone_provider}")
        if not (os.environ.get(phone_key_name) or "").strip():
            fail(f"Phone verification is on but the {phone_key_name} secret is empty.")
        if not re.fullmatch(r"[A-Z]{2}", phone_country):
            fail(f"phone_country must be a 2-letter code like US or GB (got {phone_country!r}).")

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
        "emailProvider": email_provider,
        "cybertempApiKey": "",
        "ownMailBaseUrl": "",
        "ownMailApiKey": "",
        "ownMailDomains": "",
        "gmailAddress": "",
        "gmailAppPassword": "",
        "verifyToken": env_bool("INPUT_VERIFY_EMAIL", True),
        "emailVerifyMethod": "browser",
        "phoneVerificationEnabled": phone_enabled,
        "phoneProvider": phone_provider,
        "phoneCountry": phone_country,
        "phoneApiKey": "",
        "phoneVerificationUseProxy": env_bool("INPUT_PHONE_VERIFY_USE_PROXY", True),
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
          f"email={email_provider} phone={phone_enabled} "
          f"provider={config['captchaProvider']} proxies={proxies_enabled} "
          f"verify_email={config['verifyToken']}")


if __name__ == "__main__":
    sys.exit(main())
