'''Own-domain catch-all mail via the Cloudflare Worker in cloudflare-mail-worker/.

Addresses are generated locally (catch-all accepts anything); the Worker stores
inbound mail in KV and this module polls the authenticated endpoint.
'''

import json
import os
import random
import re
import string
import time
import urllib.error
import urllib.parse
import urllib.request
from ssl_bundle import install_urllib_ssl_bundle, ssl_verify_failed_message
install_urllib_ssl_bundle()
from browser_stealth import external_api_headers

_DISCORD_LINK_PATTERN = re.compile(
    'https?://(?:click\\.discord\\.com/[^\\s\\"\'<>]+|discord(?:app)?\\.com/verify[^\\s\\"\'<>]+)',
    re.IGNORECASE,
)


class OwnMailError(Exception):
    pass


def _base_url():
    value = (os.environ.get('LUNA_OWN_MAIL_BASE_URL') or '').strip().rstrip('/')
    if not value:
        raise OwnMailError('LUNA_OWN_MAIL_BASE_URL is missing.')
    return value


def _api_key():
    value = (os.environ.get('LUNA_OWN_MAIL_API_KEY') or '').strip()
    if not value:
        raise OwnMailError('LUNA_OWN_MAIL_API_KEY is missing.')
    return value


def _domains():
    raw = (os.environ.get('LUNA_OWN_MAIL_DOMAINS') or '').strip()
    domains = [item.strip().lstrip('@').lower() for item in raw.split(',') if item.strip()]
    if not domains:
        raise OwnMailError('LUNA_OWN_MAIL_DOMAINS is missing.')
    return domains


def _sanitize_local_part(value):
    cleaned = re.sub('[^a-zA-Z0-9._+-]', '', str(value or '').strip().lower())
    cleaned = re.sub('\\.{2,}', '.', cleaned).strip('.')
    if len(cleaned) < 3:
        return ''
    return cleaned[:48]


def _random_local_part():
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=12))


def _extract_link(*blobs):
    for blob in blobs:
        match = _DISCORD_LINK_PATTERN.search(str(blob or ''))
        if match:
            return match.group(0).replace('&amp;', '&').rstrip('.,;)')
    return ''


def _http_request(method, url, headers, timeout):
    '''Return (status, body). Prefer curl_cffi Chrome TLS, fall back to urllib.'''

    try:
        from curl_cffi import requests as curl_requests
        from browser_stealth import _curl_impersonate_target, build_stealth_profile
        impersonate = _curl_impersonate_target(build_stealth_profile().chrome_major)
        response = curl_requests.request(method.upper(), url, headers=headers, timeout=timeout, impersonate=impersonate)
        return response.status_code, (response.text or '').strip()
    except ImportError:
        pass
    request = urllib.request.Request(url, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(getattr(response, 'status', 200) or 200), response.read().decode('utf-8', errors='replace').strip()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode('utf-8', errors='replace').strip()
    except urllib.error.URLError as error:
        reason = str(error.reason or error)
        if 'CERTIFICATE_VERIFY_FAILED' in reason or 'certificate verify failed' in reason.lower():
            raise OwnMailError(ssl_verify_failed_message('own-domain mail')) from error
        raise OwnMailError(f'Could not reach the mail Worker: {error.reason}') from error


def _request(method, path, *, params=None, timeout=30):
    url = f'{_base_url()}{path}'
    if params:
        url = f'{url}?{urllib.parse.urlencode(params)}'
    headers = {
        **external_api_headers(),
        'Accept': 'application/json',
        'Authorization': f'Bearer {_api_key()}',
    }
    last_error = ''
    for attempt in range(1, 4):
        status, raw = _http_request(method, url, headers, timeout)
        if status < 400:
            if not raw:
                return {}
            try:
                return json.loads(raw)
            except json.JSONDecodeError as error:
                raise OwnMailError(f'Mail Worker returned invalid JSON: {raw[:200]}') from error
        if status == 401:
            last_error = 'Mail Worker rejected the API key.'
        elif status == 403:
            last_error = 'Mail Worker rejected the address domain (check MAIL_DOMAINS).'
        elif status == 429:
            last_error = 'Mail Worker rate limited the request.'
        else:
            last_error = f'Mail Worker HTTP {status}: {raw[:200]}'
        if status in (403, 429, 500, 502, 503, 504) and attempt < 3:
            time.sleep(1.5 * attempt)
            continue
        break
    raise OwnMailError(last_error or 'Mail Worker request failed')


def create_temp_email(local=None, domain=None):
    domains = _domains()
    chosen = (domain or random.choice(domains)).strip().lstrip('@').lower()
    if chosen not in domains:
        raise OwnMailError(f'{chosen} is not in LUNA_OWN_MAIL_DOMAINS.')
    name = _sanitize_local_part(local) or _random_local_part()
    return f'{name}@{chosen}'


def get_latest_message(address):
    address = str(address or '').strip().lower()
    if not address:
        return
    payload = _request('GET', '/inbox', params={'address': address})
    if not payload.get('hasMessage'):
        return
    message = payload.get('message') or {}
    link = str(message.get('verificationLink') or '').strip()
    if not link:
        link = _extract_link(message.get('text'), message.get('html'), message.get('subject'))
    return {
        'subject': str(message.get('subject') or ''),
        'text': str(message.get('text') or ''),
        'html': str(message.get('html') or ''),
        'verificationLink': link,
    }


def release_inbox(address):
    address = str(address or '').strip().lower()
    if not address:
        return False
    try:
        _request('DELETE', '/inbox', params={'address': address})
        return True
    except OwnMailError:
        return False


def wait_for_verification_link(address, timeout_seconds=180, poll_interval=4):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        message = get_latest_message(address)
        if message and message.get('verificationLink'):
            return message['verificationLink']
        time.sleep(poll_interval)
