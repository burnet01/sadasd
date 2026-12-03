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
API_ROOT = (os.environ.get('LUNA_CYBERTEMP_API_BASE') or 'https://api.cybertemp.xyz').strip().rstrip('/')
from browser_stealth import external_api_headers
_DISCORD_LINK_PATTERN = re.compile('https?://(?:click\\.discord\\.com/[^\\s\\"\'<>]+|discord(?:app)?\\.com/verify[^\\s\\"\'<>]+)', re.IGNORECASE)

class CyberTempError(Exception):
    pass

def _api_key(explicit_key=None):
    key = (explicit_key or os.environ.get('LUNA_CYBERTEMP_API_KEY') or '').strip()
    if not key:
        raise CyberTempError('CyberTemp API key is missing. Add it in Token Gen settings.')
    return key

def _http_error_message(status_code, detail, *, path='', headers=None):
    text = (detail or '').strip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict):
        message = str(payload.get('message') or payload.get('error') or payload.get('detail') or payload.get('title') or '').strip()
        if message:
            if status_code == 401 or 'invalid api key' in message.lower():
                return 'CyberTemp API key is invalid or expired.'
            if status_code == 403:
                tier = str(payload.get('required_tier') or '').strip()
                if tier:
                    return f'CyberTemp requires the {tier} plan for this endpoint (HTTP 403).'
            if path:
                return f'CyberTemp error ({path}): {message}'
            return message
    lowered = text.lower()
    if status_code == 403 and ('cloudflare' in lowered or not text or text.lstrip().startswith('<')):
        ray = str((headers or {}).get('cf-ray') or (headers or {}).get('CF-Ray') or '').strip()
        suffix = f' (cf-ray {ray})' if ray else ''
        return f'CyberTemp blocked the request with HTTP 403 — likely Cloudflare on this IP{suffix}. Retry, or route through a proxy.'
    if text and len(text) < 240 and not text.lstrip().startswith('<'):
        return text
    return f'CyberTemp HTTP {status_code}'

def _browser_headers():
    '''Chrome-like headers; the TLS fingerprint is supplied by curl_cffi below.'''

    from browser_stealth import build_stealth_profile
    major = build_stealth_profile().chrome_major
    return {
        **external_api_headers(),
        'Accept': 'application/json',
        'Referer': 'https://www.cybertemp.xyz/',
        'Origin': 'https://www.cybertemp.xyz',
        'Sec-CH-UA': f'"Google Chrome";v="{major}", "Chromium";v="{major}", "Not_A Brand";v="24"',
        'Sec-CH-UA-Mobile': '?0',
        'Sec-CH-UA-Platform': '"Windows"',
    }

def _http_request(method, url, headers, data, timeout):
    '''Return (status, body, headers). Prefer curl_cffi Chrome TLS, fall back to urllib.'''

    try:
        from curl_cffi import requests as curl_requests
        from browser_stealth import _curl_impersonate_target, build_stealth_profile
        impersonate = _curl_impersonate_target(build_stealth_profile().chrome_major)
        response = curl_requests.request(method.upper(), url, headers=headers, data=data, timeout=timeout, impersonate=impersonate)
        return response.status_code, (response.text or '').strip(), dict(response.headers or {})
    except ImportError:
        pass
    request = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(getattr(response, 'status', 200) or 200), response.read().decode('utf-8', errors='replace').strip(), dict(response.headers or {})
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode('utf-8', errors='replace').strip(), dict(error.headers or {})
    except urllib.error.URLError as error:
        reason = str(error.reason or error)
        if 'CERTIFICATE_VERIFY_FAILED' in reason or 'certificate verify failed' in reason.lower():
            raise CyberTempError(ssl_verify_failed_message('CyberTemp')) from error
        raise CyberTempError(f'Could not reach CyberTemp: {error.reason}') from error

def _request(method, path, *, params=None, body=None, api_key=None, timeout=45):
    key = _api_key(api_key)
    url = f'{API_ROOT}{path}'
    if params:
        url = f'{url}?{urllib.parse.urlencode(params)}'
    headers = {**_browser_headers(), 'X-API-KEY': key, 'Authorization': f'Bearer {key}'}
    data = None
    if body is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(body).encode('utf-8')
    last_error = ''
    for attempt in range(1, 4):
        status, raw, response_headers = _http_request(method, url, headers, data, timeout)
        if status < 400:
            if not raw:
                return {}
            try:
                return json.loads(raw)
            except json.JSONDecodeError as error:
                raise CyberTempError(f'CyberTemp returned invalid JSON: {raw[:200]}') from error
        last_error = _http_error_message(status, raw, path=path, headers=response_headers)
        if status in (403, 429, 500, 502, 503, 504) and attempt < 3:
            time.sleep(1.5 * attempt)
            continue
        break
    raise CyberTempError(last_error or 'CyberTemp request failed')

def _parse_domain_names(payload):
    if not payload:
        return []
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get('domains') or payload.get('data') or []
    else:
        return []
    names = []
    for item in items:
        if isinstance(item, str):
            name = item.strip().lstrip('@')
            if name:
                names.append(name)
            continue
        if isinstance(item, dict):
            for key in ('domain', 'name', 'hostname', 'host', 'url'):
                value = item.get(key)
                if not value:
                    continue
                name = str(value).strip().lstrip('@').split('/')[0]
                if name:
                    names.append(name)
                break
    return names

def get_discord_domains(api_key=None):
    try:
        payload = _request('GET', '/getDomains', params={'type': 'discord', 'limit': 100, 'offset': 0}, api_key=api_key)
    except CyberTempError as error:
        if 'Endpoint not found' not in str(error):
            raise
        payload = _request('GET', '/getDomains', params={'limit': 100, 'offset': 0}, api_key=api_key)
    domains = _parse_domain_names(payload)
    if not domains:
        raise CyberTempError('CyberTemp returned no Discord domains. Check your plan or try again later.')
    return domains

def _sanitize_local_part(value):
    cleaned = re.sub('[^a-zA-Z0-9._+-]', '', str(value or '').strip().lower())
    cleaned = cleaned.strip('.')
    if len(cleaned) < 3:
        cleaned = ''.join(random.choices(string.ascii_lowercase + string.digits, k=10))
    return cleaned[:48]

def _random_local_part():
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=12))

def _warm_inbox(address, api_key=None):
    _request('GET', '/getMail', params={'email': address, 'limit': 1, 'offset': 0}, api_key=api_key)

def create_temp_email(local=None, domain=None):
    discord_domains = get_discord_domains()
    chosen_domain = (domain or random.choice(discord_domains)).strip().lstrip('@')
    if chosen_domain not in discord_domains:
        raise CyberTempError('Selected CyberTemp domain is not a dedicated Discord domain.')
    username = _sanitize_local_part(local) if local else _random_local_part()
    address = f'{username}@{chosen_domain}'
    _warm_inbox(address)
    return address

def _normalize_message(raw):
    if not isinstance(raw, dict):
        return
    subject = str(raw.get('subject') or '')
    text = str(raw.get('text') or raw.get('body') or raw.get('body_text') or '')
    html = str(raw.get('html') or raw.get('content') or raw.get('body_html') or '')
    blob = ' '.join((part for part in (text, html, subject) if part))
    link_match = _DISCORD_LINK_PATTERN.search(blob)
    verification_link = str(raw.get('verificationLink') or raw.get('link') or '').strip()
    if not verification_link:
        if link_match:
            verification_link = link_match.group(0)
    return {'subject': subject, 'text': text, 'html': html, 'verificationLink': verification_link}

def get_mailbox(email_address, api_key=None):
    return _request('GET', '/getMail', params={'email': email_address, 'limit': 25, 'offset': 0}, api_key=api_key)

def _messages_from_payload(payload):
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in ('messages', 'emails', 'data'):
        value = payload.get(key)
        if isinstance(value, list):
            return value
    return []

def get_latest_message(email_address):
    payload = get_mailbox(email_address)
    messages = _messages_from_payload(payload)
    if not messages:
        return
    for raw in messages:
        message = _normalize_message(raw)
        if not message:
            continue
        return message

def release_inbox(email_address, api_key=None):
    '''
    Delete a CyberTemp inbox after use (frees active inbox slots on free plans).
    Tries the documented user-inbox delete, then legacy /inbox/{address}.
    '''

    address = str(email_address or '').strip()
    if not address or '@' not in address:
        return False
    def _delete_succeeded(error):
        message = str(error).lower()
        return 'not found' in message or '404' in message or 'does not exist' in message

    def _try_delete(method, path, body=None):
        try:
            _request(method, path, body=body, api_key=api_key)
            return True
        except CyberTempError as error:
            if _delete_succeeded(error):
                return True
            return False

    if _try_delete('DELETE', '/user/inboxes', body={'inbox_address': address}):
        return True
    for path in f'/inbox/{address}', f'/inbox/{urllib.parse.quote(address, safe='')}':
        if _try_delete('DELETE', path):
            return True
    return False

def wait_for_verification_link(email_address, timeout_seconds=180, poll_interval=4):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        message = get_latest_message(email_address)
        if message:
            link = message.get('verificationLink')
            if link:
                return link
            subject = (message.get('subject') or '').lower()
            if 'discord' in subject or 'verify' in subject:
                for key in ('verificationLink', 'text', 'html'):
                    value = message.get(key) or ''
                    match = _DISCORD_LINK_PATTERN.search(str(value))
                    if match:
                        return match.group(0)
        time.sleep(poll_interval)

