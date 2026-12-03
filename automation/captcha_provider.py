import os

def normalize_captcha_provider(name):
    value = (name or os.environ.get('LUNA_CAPTCHA_PROVIDER') or 'NopeCHA').strip().lower()
    value = value.replace(' ', '').replace('-', '').replace('_', '')
    if value in ('nonecap',):
        return 'NoneCap'
    if value in ('openrouter', 'router', 'openrouterai'):
        return 'NoneCap'
    if value in ('nopecha',):
        return 'NopeCHA'
    return 'NopeCHA'

def active_captcha_provider():
    return normalize_captcha_provider(os.environ.get('LUNA_CAPTCHA_PROVIDER'))

def captcha_log_source():
    return 'CAPTCHA'

def uses_nopecha_extension():
    return active_captcha_provider() == 'NopeCHA'

def uses_nonecap_extension():
    return active_captcha_provider() == 'NoneCap'

def uses_captcha_extension():
    return uses_nopecha_extension() or uses_nonecap_extension()

def normalize_registration_method(value):
    text = str(value or os.environ.get('LUNA_REGISTRATION_METHOD') or 'browser').strip().lower()
    if text in ('api', 'discord_api', 'discordapi', 'discord-api', 'http'):
        return 'api'
    return 'browser'

def registration_uses_browser(method):
    return normalize_registration_method(method) == 'browser'

