import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from ssl_bundle import install_urllib_ssl_bundle, ssl_verify_failed_message
install_urllib_ssl_bundle()
BASE_URL = 'https://lunamail.vercel.app'

class LunaMailError(Exception):
    pass

def _api_key():
    key = os.environ.get('LUNA_MAIL_API_KEY', '').strip()
    if not key:
        raise LunaMailError('LUNA Mail API key is missing. Log in and use Built-In LUNA API in Token Gen settings.')
    return key

def _sanitize_local_part(value):
    text = re.sub('[^a-zA-Z0-9._+-]', '', str(value or '').strip().lower())
    text = re.sub('\\.{2,}', '.', text).strip('.')
    if not text:
        return
    if len(text) > 64:
        text = text[:64].rstrip('.')
    return text or None

def _request(method, path, *, params=None, body=None, timeout=30):
    url = f'{BASE_URL}{path}'
    if params:
        url = f'{url}?{urllib.parse.urlencode(params)}'
    headers = {'Authorization': f'Bearer {_api_key()}', 'Accept': 'application/json'}
    data = None
    if body is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(body).encode('utf-8')
    request = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as error:
        detail = error.read().decode('utf-8', errors='replace')
        try:
            parsed = json.loads(detail)
            message = parsed.get('error') or parsed.get('message') or detail
        except json.JSONDecodeError:
            message = detail or str(error)
        raise LunaMailError(f'LUNA Mail API error ({error.code}): {message}') from error
    except urllib.error.URLError as error:
        reason = str(error.reason or error)
        if 'CERTIFICATE_VERIFY_FAILED' in reason or 'certificate verify failed' in reason.lower():
            raise LunaMailError(ssl_verify_failed_message('LUNA Mail')) from error
        raise LunaMailError(f'Could not reach LUNA Mail: {error.reason}') from error
    if not payload.get('success'):
        message = payload.get('error') or payload.get('message') or 'Request failed'
        raise LunaMailError(message)
    return payload.get('data') or {}

def create_temp_email(local=None, domain=None):
    body = {}
    if local:
        cleaned = _sanitize_local_part(local)
        if cleaned:
            body['local'] = cleaned
    if domain:
        body['domain'] = str(domain).strip().lstrip('@')
    data = _request('POST', '/api/v1/inbox', body=body)
    address = data.get('address')
    if not address:
        raise LunaMailError('LUNA Mail did not return an email address.')
    return address

def get_latest_message(address):
    data = _request('GET', '/api/v1/inbox/latest', params={'address': address})
    if not data.get('hasMessage'):
        return
    return data.get('message')

def wait_for_verification_link(address, timeout_seconds=180, poll_interval=4):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        message = get_latest_message(address)
        if message:
            link = message.get('verificationLink')
            if link:
                return link
            subject = (message.get('subject') or '').lower()
            if 'discord' in subject or 'verify' in subject:
                for key in ('verificationLink', 'text', 'html'):
                    value = message.get(key) or ''
                    if 'discord.com' in value or 'click.discord.com' in value:
                        if message.get('verificationLink'):
                            return message['verificationLink']
        time.sleep(poll_interval)

