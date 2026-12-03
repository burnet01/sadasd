import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from ssl_bundle import install_urllib_ssl_bundle, secure_urlopen
install_urllib_ssl_bundle()
API_BASE = (os.environ.get('LUNA_HEROSMS_API_BASE') or 'https://hero-sms.com/stubs/handler_api.php').strip()
from browser_stealth import external_api_headers
DISCORD_SERVICE = 'ds'
COUNTRY_ID_BY_ISO = {'US': 12, 'GB': 16, 'CA': 36, 'DE': 43, 'FR': 78, 'NL': 48, 'UA': 1, 'PL': 15, 'RO': 32, 'PH': 4, 'SE': 46, 'ES': 56, 'IT': 86, 'BR': 73, 'MX': 54, 'IN': 22, 'ID': 6, 'AU': 175, 'AT': 50, 'BE': 82, 'CZ': 63, 'DK': 172, 'FI': 163, 'IE': 23, 'NO': 174, 'PT': 117, 'CH': 173, 'TR': 62, 'VN': 10, 'TH': 52, 'MY': 7, 'SG': 196, 'ZA': 31, 'EG': 21, 'NG': 187, 'KE': 8, 'UG': 75, 'KZ': 2, 'AE': 95}

class HeroSMSError(Exception):
    pass

def _api_key(explicit_key=None):
    key = (explicit_key or os.environ.get('LUNA_HEROSMS_API_KEY') or '').strip()
    if not key:
        raise HeroSMSError('HeroSMS API key is missing. Add it in Token Gen settings.')
    return key

def _country_id(country_iso):
    iso = (country_iso or 'US').strip().upper()
    if iso in COUNTRY_ID_BY_ISO:
        return COUNTRY_ID_BY_ISO[iso]
    raise HeroSMSError(f'HeroSMS does not have a country mapping for {iso}. Pick another country in Token Gen phone settings or extend hero_sms_client.COUNTRY_ID_BY_ISO.')

def _parse_phone(full_number, country_iso='US'):
    digits = re.sub('\\D', '', str(full_number or ''))
    if not digits:
        raise HeroSMSError('HeroSMS returned an empty phone number.')
    iso = (country_iso or 'US').strip().upper()
    if iso == 'US' and digits.startswith('1') and len(digits) >= 11:
        national = digits[1:]
        return {'cc': '1', 'national': national, 'e164': f'+{digits}', 'display': national}
    return {'cc': '', 'national': digits, 'e164': f'+{digits}', 'display': digits}

def _http_error_message(status_code, detail):
    text = (detail or '').strip()
    if status_code == 403:
        if 'error 1010' in text.lower() or 'browser_signature_banned' in text.lower():
            return 'HeroSMS blocked the request (Cloudflare). Restart the app and try again; if this persists, contact HeroSMS support.'
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict):
        title = str(payload.get('title') or payload.get('error') or '').strip()
        details = str(payload.get('details') or payload.get('detail') or payload.get('message') or '').strip()
        if title == 'BAD_KEY' or status_code == 401:
            return 'HeroSMS API key is invalid.'
        if title:
            return details or title
    if text and len(text) < 240 and not text.lstrip().startswith('<'):
        return text
    return f'HeroSMS HTTP {status_code}'

def _request(action, api_key, **params):
    query = {'api_key': api_key, 'action': action, **params}
    url = f'{API_BASE}?{urllib.parse.urlencode(query)}'
    request = urllib.request.Request(url, method='GET', headers=external_api_headers(accept='text/plain, application/json, */*'))
    try:
        with secure_urlopen(request, timeout=45) as response:
            raw = response.read().decode('utf-8', errors='replace').strip()
    except urllib.error.HTTPError as error:
        detail = error.read().decode('utf-8', errors='replace')
        raise HeroSMSError(_http_error_message(error.code, detail)) from error
    except urllib.error.URLError as error:
        raise HeroSMSError(f'Could not reach HeroSMS: {error.reason}') from error
    if raw.startswith('ACCESS_') or raw.startswith('STATUS_'):
        return raw
    errors = {'NO_NUMBERS': 'No Discord numbers available for the selected country.', 'NO_BALANCE': 'HeroSMS account balance is too low.', 'BAD_KEY': 'HeroSMS API key is invalid.', 'BAD_ACTION': 'HeroSMS rejected the request (bad action).', 'BAD_SERVICE': 'HeroSMS does not recognize the Discord service code.', 'ERROR_SQL': 'HeroSMS server error. Try again shortly.'}
    for code, message in errors.items():
        if raw != code:
            if not raw.startswith(f'{code}:'):
                continue
        raise HeroSMSError(message)
    if raw.upper().startswith('WRONG_MAX_PRICE'):
        raise HeroSMSError('HeroSMS price limit too low for available numbers.')
    raise HeroSMSError(raw or 'HeroSMS request failed.')

def _set_status(activation_id, status_code, api_key=None):
    key = _api_key(api_key)
    _request('setStatus', key, id=str(activation_id), status=str(status_code))

def purchase_discord_number(api_key=None, country='US'):
    key = _api_key(api_key)
    country_id = _country_id(country)
    raw = _request('getNumber', key, service=DISCORD_SERVICE, country=str(country_id))
    if not raw.startswith('ACCESS_NUMBER:'):
        raise HeroSMSError(f'Unexpected HeroSMS response: {raw[:120]}')
    parts = raw.split(':')
    if len(parts) < 3:
        raise HeroSMSError('HeroSMS number response was malformed.')
    activation_id = parts[1].strip()
    phone_raw = ':'.join(parts[2:]).strip()
    if not activation_id or not phone_raw:
        raise HeroSMSError('HeroSMS did not return activation id or phone number.')
    try:
        _set_status(activation_id, 1, api_key=key)
    except HeroSMSError:
        pass
    parsed = _parse_phone(phone_raw, country_iso=country)
    return {'order_id': activation_id, **parsed}

def wait_for_sms_code(order_id, api_key=None, timeout_seconds=120, poll_interval=4):
    key = _api_key(api_key)
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        raw = _request('getStatus', key, id=str(order_id))
        if raw.startswith('STATUS_OK:'):
            blob = raw.split(':', 1)[1].strip()
            match = re.search('\\b(\\d{4,8})\\b', blob)
            if match:
                return match.group(1)
            return blob
        if raw == 'STATUS_WAIT_CODE':
            time.sleep(poll_interval)
            continue
        if raw == 'STATUS_WAIT_RETRY':
            time.sleep(poll_interval)
            continue
        if raw == 'STATUS_WAIT_RESEND':
            time.sleep(poll_interval)
            continue
        if raw == 'STATUS_CANCEL':
            raise HeroSMSError('HeroSMS activation was cancelled.')
        time.sleep(poll_interval)
    raise HeroSMSError('Timed out waiting for SMS verification code from HeroSMS.')

def cancel_order(order_id, api_key=None):
    try:
        _set_status(order_id, 8, api_key=api_key)
        return
    except Exception:
        return

def complete_order(order_id, api_key=None):
    try:
        _set_status(order_id, 6, api_key=api_key)
        return
    except Exception:
        return

