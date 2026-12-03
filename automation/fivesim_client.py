import json
import os
import re
import time
import urllib.error
import urllib.request
from ssl_bundle import install_urllib_ssl_bundle, secure_urlopen
install_urllib_ssl_bundle()
API_ROOT = (os.environ.get('LUNA_5SIM_API_BASE') or 'https://5sim.net/v1').strip().rstrip('/')
DISCORD_PRODUCT = 'discord'
DEFAULT_OPERATOR = 'any'
COUNTRY_SLUG_BY_ISO = {'US': 'usa', 'GB': 'england', 'CA': 'canada', 'DE': 'germany', 'FR': 'france', 'NL': 'netherlands', 'UA': 'ukraine', 'PL': 'poland', 'RO': 'romania', 'PH': 'philippines', 'SE': 'sweden', 'ES': 'spain', 'IT': 'italy', 'BR': 'brazil', 'MX': 'mexico', 'IN': 'india', 'ID': 'indonesia', 'AU': 'australia', 'AT': 'austria', 'BE': 'belgium', 'CZ': 'czech', 'DK': 'denmark', 'FI': 'finland', 'IE': 'ireland', 'NO': 'norway', 'PT': 'portugal', 'CH': 'switzerland', 'TR': 'turkey', 'VN': 'vietnam', 'TH': 'thailand', 'MY': 'malaysia', 'SG': 'singapore', 'ZA': 'southafrica', 'EG': 'egypt', 'NG': 'nigeria', 'KE': 'kenya', 'KZ': 'kazakhstan', 'AE': 'unitedarabemirates'}
from browser_stealth import external_api_headers

class FiveSimError(Exception):
    pass

def _api_key(explicit_key=None):
    key = (explicit_key or os.environ.get('LUNA_5SIM_API_KEY') or '').strip()
    if not key:
        raise FiveSimError('5sim API key is missing. Add it in Token Gen settings.')
    return key

def _country_slug(country_iso):
    iso = (country_iso or 'US').strip().upper()
    if iso in COUNTRY_SLUG_BY_ISO:
        return COUNTRY_SLUG_BY_ISO[iso]
    raise FiveSimError(f'5sim does not have a country mapping for {iso}. Pick another country in Token Gen phone settings or extend fivesim_client.COUNTRY_SLUG_BY_ISO.')

def _parse_phone(full_number, country_iso='US'):
    digits = re.sub('\\D', '', str(full_number or ''))
    if not digits:
        raise FiveSimError('5sim returned an empty phone number.')
    iso = (country_iso or 'US').strip().upper()
    if iso == 'US' and digits.startswith('1') and len(digits) >= 11:
        national = digits[1:]
        return {'cc': '1', 'national': national, 'e164': f'+{digits}', 'display': national}
    if digits:
        return {'cc': '', 'national': digits, 'e164': f'+{digits}', 'display': digits}
    return {'cc': None, 'national': None, 'e164': '', 'display': digits}

def _http_error_message(status_code, detail):
    text = (detail or '').strip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict):
        message = str(payload.get('message') or payload.get('detail') or payload.get('title') or '').strip()
        if message:
            if status_code in (401, 403):
                return '5sim API key is invalid or not authorized.'
            return message
    if text and len(text) < 240 and not text.lstrip().startswith('<'):
        return text
    return f'5sim HTTP {status_code}'

def _request(method, path, api_key, *, json_body=None):
    url = f'{API_ROOT}{path}'
    headers = {**external_api_headers(), 'Authorization': f'Bearer {api_key}'}
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    request = urllib.request.Request(url, data=data, method=method.upper(), headers=headers)
    try:
        with secure_urlopen(request, timeout=45) as response:
            raw = response.read().decode('utf-8', errors='replace').strip()
    except urllib.error.HTTPError as error:
        detail = error.read().decode('utf-8', errors='replace')
        raise FiveSimError(_http_error_message(error.code, detail)) from error
    except urllib.error.URLError as error:
        raise FiveSimError(f'Could not reach 5sim: {error.reason}') from error
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise FiveSimError(f'5sim returned invalid JSON: {raw[:200]}') from error
    return payload

def _extract_code(payload):
    if not isinstance(payload, dict):
        return
    direct = str(payload.get('code') or '').strip()
    if direct:
        match = re.search('\\b(\\d{4,8})\\b', direct)
        if match:
            return match.group(1)
        return direct
    sms_list = payload.get('sms')
    if isinstance(sms_list, list):
        for item in sms_list:
            if not isinstance(item, dict):
                continue
            code = str(item.get('code') or '').strip()
            if code:
                match = re.search('\\b(\\d{4,8})\\b', code)
                if match:
                    return match.group(1)
                return code
            text = str(item.get('text') or '').strip()
            if text:
                match = re.search('\\b(\\d{4,8})\\b', text)
                if match:
                    return match.group(1)

def purchase_discord_number(api_key=None, country='US'):
    key = _api_key(api_key)
    country_slug = _country_slug(country)
    path = f'/user/buy/activation/{country_slug}/{DEFAULT_OPERATOR}/{DISCORD_PRODUCT}'
    payload = _request('GET', path, key)
    order_id = payload.get('id')
    phone_raw = payload.get('phone')
    if order_id is None or not phone_raw:
        raise FiveSimError('5sim order response did not include order id or phone number.')
    parsed = _parse_phone(phone_raw, country_iso=country)
    return {'order_id': str(order_id), **parsed}

def check_order(order_id, api_key=None):
    key = _api_key(api_key)
    return _request('GET', f'/user/check/{order_id}', key)

def wait_for_sms_code(order_id, api_key=None, timeout_seconds=120, poll_interval=4):
    key = _api_key(api_key)
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        payload = check_order(order_id, api_key=key)
        status = str(payload.get('status') or '').upper()
        code = _extract_code(payload)
        if code:
            return code
        if status in ('CANCELED', 'TIMEOUT', 'BANNED', 'FINISHED'):
            if status == 'FINISHED':
                code = _extract_code(payload)
                if code:
                    return code
            raise FiveSimError(f'5sim order ended with status {status or 'unknown'}.')
        time.sleep(poll_interval)
    raise FiveSimError('Timed out waiting for SMS verification code from 5sim.')

def cancel_order(order_id, api_key=None):
    key = _api_key(api_key)
    try:
        _request('GET', f'/user/cancel/{order_id}', key)
        return
    except Exception:
        return

def complete_order(order_id, api_key=None):
    key = _api_key(api_key)
    try:
        _request('GET', f'/user/finish/{order_id}', key)
        return
    except Exception:
        return

# WARNING: Decompyle incomplete
