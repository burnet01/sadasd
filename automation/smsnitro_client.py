import json
import os
import re
import time
import urllib.error
import urllib.request
from ssl_bundle import install_urllib_ssl_bundle, secure_urlopen
install_urllib_ssl_bundle()
API_ROOT = (os.environ.get('LUNA_SMSNITRO_API_BASE') or 'https://smsnitro.com/api/v1').strip().rstrip('/')
DISCORD_PRODUCT = 'discord'
DEFAULT_OPERATOR = 'any'
COUNTRY_SLUG_BY_ISO = {'US': 'usa', 'GB': 'england', 'CA': 'canada', 'DE': 'germany', 'FR': 'france', 'NL': 'netherlands', 'UA': 'ukraine', 'PL': 'poland', 'RO': 'romania', 'PH': 'philippines', 'SE': 'sweden', 'ES': 'spain', 'IT': 'italy', 'BR': 'brazil', 'MX': 'mexico', 'IN': 'india', 'ID': 'indonesia', 'AU': 'australia', 'AT': 'austria', 'BE': 'belgium', 'CZ': 'czech', 'DK': 'denmark', 'FI': 'finland', 'IE': 'ireland', 'NO': 'norway', 'PT': 'portugal', 'CH': 'switzerland', 'TR': 'turkey', 'VN': 'vietnam', 'TH': 'thailand', 'MY': 'malaysia', 'SG': 'singapore', 'ZA': 'southafrica', 'EG': 'egypt', 'NG': 'nigeria', 'KE': 'kenya', 'UG': 'uganda', 'KZ': 'kazakhstan', 'AE': 'unitedarabemirates'}
from browser_stealth import external_api_headers

def _parse_order_timestamp(value):
    if not value:
        return
    text = str(value).strip()
    if not text:
        return
    try:
        from datetime import datetime, timezone
        if text.endswith('Z'):
            text = text[:-1] + '+00:00'
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except Exception:
        return

def _wait_for_smsnitro_cancel_window(order_created_at=None, server=None):
    '''SMS Nitro Server 1: cancel/refund only after ~2 minutes (see API docs).'''

    min_seconds = 125 if int(server or 1) == 1 else 50
    created = _parse_order_timestamp(order_created_at)
    if created:
        from datetime import datetime, timezone
        elapsed = (datetime.now(timezone.utc) - created).total_seconds()
        remaining = min_seconds - elapsed
        if remaining > 0:
            time.sleep(remaining)
        return
    time.sleep(min_seconds)

class SMSNitroError(Exception):
    pass

def _api_key(explicit_key=None):
    key = (explicit_key or os.environ.get('LUNA_SMSNITRO_API_KEY') or '').strip()
    if not key:
        raise SMSNitroError('SMS Nitro API key is missing. Add it in Token Gen settings.')
    return key

def _country_slug(country_iso):
    iso = (country_iso or 'US').strip().upper()
    if iso in COUNTRY_SLUG_BY_ISO:
        return COUNTRY_SLUG_BY_ISO[iso]
    raise SMSNitroError(f'SMS Nitro does not have a country mapping for {iso}. Pick another country in Token Gen phone settings or extend smsnitro_client.COUNTRY_SLUG_BY_ISO.')

def _parse_phone(full_number, country_iso='US'):
    digits = re.sub('\\D', '', str(full_number or ''))
    if not digits:
        raise SMSNitroError('SMS Nitro returned an empty phone number.')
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
        message = ''
        if isinstance(payload.get('detail'), str):
            message = payload['detail'].strip()
        elif isinstance(payload.get('detail'), list) and payload['detail']:
            first = payload['detail'][0]
            if isinstance(first, dict):
                message = str(first.get('msg') or '').strip()
        if not message:
            message = str(payload.get('message') or payload.get('title') or '').strip()
        if message:
            if status_code == 402:
                return 'SMS Nitro account balance is too low.'
            if status_code == 409:
                return 'No Discord numbers available for the selected country (SMS Nitro).'
            if status_code in (401, 403):
                return 'SMS Nitro API key is invalid or not authorized.'
            if status_code == 404:
                return 'SMS Nitro does not recognize the Discord service or country.'
            return message
    if status_code == 402:
        return 'SMS Nitro account balance is too low.'
    if status_code == 409:
        return 'No Discord numbers available for the selected country (SMS Nitro).'
    if text and len(text) < 240 and not text.lstrip().startswith('<'):
        return text
    return f'SMS Nitro HTTP {status_code}'

def _request(method, path, api_key, *, json_body=None):
    url = f'{API_ROOT}{path}'
    headers = {**external_api_headers(), 'X-Api-Key': api_key, 'Accept': 'application/json'}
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
        raise SMSNitroError(_http_error_message(error.code, detail)) from error
    except urllib.error.URLError as error:
        raise SMSNitroError(f'Could not reach SMS Nitro: {error.reason}') from error
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise SMSNitroError(f'SMS Nitro returned invalid JSON: {raw[:200]}') from error
    return payload

def _extract_code_from_order(payload):
    if not isinstance(payload, dict):
        return
    messages = payload.get('messages')
    if isinstance(messages, list):
        for item in messages:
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
    body = {'product': DISCORD_PRODUCT, 'country': country_slug, 'operator': DEFAULT_OPERATOR}
    payload = _request('POST', '/orders', key, json_body=body)
    order_id = payload.get('id')
    phone_raw = payload.get('phone')
    if order_id is None or not phone_raw:
        raise SMSNitroError('SMS Nitro order response did not include order id or phone number.')
    parsed = _parse_phone(phone_raw, country_iso=country)
    return {'order_id': str(order_id), 'server': payload.get('server'), 'created_at': payload.get('created_at'), **parsed}

def check_order(order_id, api_key=None):
    key = _api_key(api_key)
    return _request('GET', f'/orders/{order_id}', key)

def wait_for_sms_code(order_id, api_key=None, timeout_seconds=120, poll_interval=4):
    key = _api_key(api_key)
    deadline = time.monotonic() + timeout_seconds
    terminal = frozenset({'banned', 'closed', 'failed', 'expired', 'canceled', 'finished', 'cancelled'})
    while time.monotonic() < deadline:
        payload = check_order(order_id, api_key=key)
        code = _extract_code_from_order(payload)
        if code:
            return code
        status = str(payload.get('status') or '').lower()
        if status in terminal:
            code = _extract_code_from_order(payload)
            if code:
                return code
            raise SMSNitroError(f'SMS Nitro order ended with status {status or 'unknown'}.')
        time.sleep(poll_interval)
    raise SMSNitroError('Timed out waiting for SMS verification code from SMS Nitro.')

def cancel_order(order_id, api_key=None, *, order_created_at=None, server=None):
    key = _api_key(api_key)
    _wait_for_smsnitro_cancel_window(order_created_at, server)
    deadline = time.monotonic() + 120
    if time.monotonic() < deadline:
        try:
            _request('POST', f'/orders/{order_id}/cancel', key)
        except SMSNitroError as error:
            message = str(error).lower()
            if any((token in message for token in ('wait', 'minute', 'min', 'too early', 'cannot cancel'))):
                time.sleep(12)
        except Exception:
            return

def complete_order(order_id, api_key=None):
    key = _api_key(api_key)
    try:
        _request('POST', f'/orders/{order_id}/finish', key)
        return
    except Exception:
        return

# WARNING: Decompyle incomplete
