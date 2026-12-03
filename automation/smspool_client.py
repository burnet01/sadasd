import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from ssl_bundle import install_urllib_ssl_bundle, secure_urlopen
install_urllib_ssl_bundle()
API_BASE = 'https://api.smspool.net'
DISCORD_SERVICE = 'Discord'

class SMSPoolError(Exception):
    pass

def _api_key(explicit_key=None):
    key = (explicit_key or os.environ.get('LUNA_SMSPOOL_API_KEY') or '').strip()
    if not key:
        raise SMSPoolError('SMSPool API key is missing. Add it in Token Gen settings.')
    return key

def _post_form(path, fields, *, retries=4):
    body = urllib.parse.urlencode(fields).encode('utf-8')
    request = urllib.request.Request(f'{API_BASE}{path}', data=body, method='POST', headers={'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'})
    last_error = None
    for attempt in range(retries):
        try:
            with secure_urlopen(request, timeout=45) as response:
                raw = response.read().decode('utf-8', errors='replace')
        except urllib.error.HTTPError as error:
            detail = error.read().decode('utf-8', errors='replace').strip()
            message = f'SMSPool HTTP {error.code}: {detail or error.reason or 'server error'}'
            last_error = SMSPoolError(message)
            if error.code in (500, 502, 503, 504) and attempt + 1 < retries:
                time.sleep(min(2 ** attempt, 8))
            continue
        except urllib.error.URLError as error:
            last_error = SMSPoolError(f'Could not reach SMSPool: {error.reason}')
            if attempt + 1 < retries:
                time.sleep(min(2 ** attempt, 8))
            continue
        break
    else:
        if last_error:
            raise last_error
        raise SMSPoolError('SMSPool request failed.')
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise SMSPoolError(f'SMSPool returned invalid JSON: {raw[:200]}') from error
    return payload

def purchase_discord_number(api_key=None, country='US'):
    key = _api_key(api_key)
    payload = _post_form('/purchase/sms', {'key': key, 'country': country, 'service': DISCORD_SERVICE})
    if not (payload.get('success') or payload.get('order_id')):
        message = payload.get('message') or payload.get('error') or 'Could not order a Discord number.'
        raise SMSPoolError(message)
    order_id = payload.get('order_id') or payload.get('orderid')
    cc = str(payload.get('cc') or '').strip()
    national = str(payload.get('phonenumber') or payload.get('number') or '').strip()
    if not order_id or not national:
        raise SMSPoolError('SMSPool order response did not include order_id or phone number.')
    digits = re.sub('\\D', '', national)
    cc_digits = re.sub('\\D', '', cc)
    from phone_format import format_e164, split_cc_and_national
    cc_digits, national_digits = split_cc_and_national(digits, cc_digits, country)
    e164 = format_e164(national_digits=national_digits, cc=cc_digits, country_iso=country)
    return {'order_id': order_id, 'cc': cc_digits, 'national': national_digits, 'e164': e164, 'display': national}

def check_order(order_id, api_key=None):
    key = _api_key(api_key)
    return _post_form('/sms/check', {'key': key, 'orderid': order_id})

def wait_for_sms_code(order_id, api_key=None, timeout_seconds=120, poll_interval=4):
    deadline = time.monotonic() + timeout_seconds
    transient_errors = 0
    while time.monotonic() < deadline:
        try:
            payload = check_order(order_id, api_key=api_key)
            transient_errors = 0
        except SMSPoolError as error:
            message = str(error)
            if 'HTTP 5' in message or 'Could not reach SMSPool' in message:
                transient_errors += 1
                if transient_errors >= 20:
                    raise SMSPoolError(f'SMSPool kept failing while polling for SMS ({transient_errors} errors). Last: {message}') from error
                time.sleep(min(poll_interval, 6))
        status = payload.get('status')
        sms = (payload.get('sms') or payload.get('code') or '').strip()
        full_sms = (payload.get('full_sms') or '').strip()
        blob = sms or full_sms
        if blob:
            match = re.search('\\b(\\d{4,8})\\b', blob)
            if match:
                return match.group(1)
            return blob
        if status in (3, '3'):
            raise SMSPoolError('SMSPool reported code ready but no SMS text was returned.')
        if status in (6, '6', 'cancelled', 'refunded'):
            raise SMSPoolError('SMSPool order was cancelled or refunded (number may have expired before Discord SMS arrived).')
        time.sleep(poll_interval)
    raise SMSPoolError('Timed out waiting for SMS verification code from SMSPool.')

def cancel_order(order_id, api_key=None):
    key = _api_key(api_key)
    try:
        _post_form('/sms/cancel', {'key': key, 'orderid': order_id})
        return
    except Exception:
        return

