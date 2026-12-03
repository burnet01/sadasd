'''
Discord account registration via HTTP API (no browser for signup).

Requires NoneCap API for hCaptcha. Uses curl_cffi Chrome TLS + residential proxy.
'''

from __future__ import annotations
import base64
import json
import os
import re
import time
from discord_register import emit, example_account
from session_control import should_stop
_MONTHS = {'january': 1, 'february': 2, 'march': 3, 'april': 4, 'may': 5, 'june': 6, 'july': 7, 'august': 8, 'september': 9, 'october': 10, 'november': 11, 'december': 12}
DISCORD_REGISTER_URL = 'https://discord.com/register'
DISCORD_REGISTER_API = 'https://discord.com/api/v9/auth/register'
DISCORD_EXPERIMENTS = 'https://discord.com/api/v9/experiments?with_guild_experiments=true'
DISCORD_USER_ME = 'https://discord.com/api/v9/users/@me'
DISCORD_USER_PHONE = 'https://discord.com/api/v9/users/@me/phone'
DISCORD_PHONE_VERIFY = 'https://discord.com/api/v9/phone-verifications/verify'
DISCORD_CHANNELS_ME = 'https://discord.com/channels/@me'

def _check_stop():
    if should_stop():
        from discord_register import SessionStopped
        raise SessionStopped('Stopped by user')

def _dob_iso(account) -> 'str':
    month_name = str(account.get('birth_month') or 'January').strip().lower()
    month = _MONTHS.get(month_name, 1)
    day = int(str(account.get('birth_day') or '15').strip() or 15)
    year = int(str(account.get('birth_year') or '2000').strip() or 2000)
    day = max(1, min(day, 28))
    year = max(1980, min(year, 2006))
    return f'{year:04d}-{month:02d}-{day:02d}'

def _client_build_number() -> 'int':
    raw = os.environ.get('LUNA_DISCORD_CLIENT_BUILD', '361315').strip()
    try:
        return int(raw)
    except ValueError:
        return 361315

def build_x_super_properties(profile) -> 'str':
    return build_x_super_properties_for_ua(profile, profile.user_agent)

def build_x_super_properties_for_ua(profile, user_agent: 'str', *, register_page: 'bool'=False) -> 'str':
    chrome_full = profile.chrome_full
    match = re.search('Chrome/([\\d.]+)', str(user_agent or ''))
    if match:
        chrome_full = match.group(1)
    if register_page:
        referrer = 'https://discord.com/register'
        referring_domain = 'discord.com'
    else:
        referrer = ''
        referring_domain = ''
    payload = {'os': 'Windows', 'browser': 'Chrome', 'device': '', 'system_locale': 'en-US', 'browser_user_agent': user_agent, 'browser_version': chrome_full, 'os_version': '10', 'referrer': referrer, 'referring_domain': referring_domain, 'referrer_current': referrer, 'referring_domain_current': referring_domain, 'release_channel': 'stable', 'client_build_number': _client_build_number(), 'client_event_source': None, 'design_id': 0}
    return base64.b64encode(json.dumps(payload, separators=(',', ':')).encode('utf-8')).decode('ascii')

def _chrome_major_from_ua(user_agent: 'str', fallback: 'str') -> 'str':
    match = re.search('Chrome/(\\d+)', str(user_agent or ''))
    if match:
        return match.group(1)
    return str(fallback or '131')

def _proxy_dict(normalized):
    from proxy_config import proxy_url_from_normalized
    if not isinstance(normalized, dict):
        return
    url = proxy_url_from_normalized(normalized)
    if not url:
        return
    return {'http': url, 'https': url}

class DiscordApiSession:
    def __init__(self, proxy=None):
        from browser_stealth import build_stealth_profile, _curl_impersonate_target
        try:
            from curl_cffi import requests as curl_requests
        except ImportError as exc:
            raise RuntimeError('Discord API mode requires curl_cffi (run Setup LUNADriver / pip install -r requirements.txt).') from exc
        self.profile = build_stealth_profile()
        self.impersonate = _curl_impersonate_target(self.profile.chrome_major)
        self.session = curl_requests.Session(impersonate=self.impersonate)
        self.fingerprint = ''
        self.auth_token = ''
        self.captcha_submit_ua = ''
        proxies = _proxy_dict(proxy)
        if proxies:
            self.session.proxies = proxies

    def _recreate_session(self, impersonate: 'str') -> 'None':
        from curl_cffi import requests as curl_requests
        cookies = self.session.cookies
        proxies = getattr(self.session, 'proxies', None) or {}
        self.session = curl_requests.Session(impersonate=impersonate)
        if proxies:
            self.session.proxies = proxies
        self.session.cookies.update(cookies)
        self.impersonate = impersonate

    def restore_register_client_identity(self) -> 'None':
        """Local Chrome TLS + UA for uncaptcha'd register/challenge requests."""

        from browser_stealth import _curl_impersonate_target
        self.clear_captcha_submit_user_agent()
        target = _curl_impersonate_target(self.profile.chrome_major)
        if target != self.impersonate:
            self._recreate_session(target)

    def apply_captcha_submit_identity(self, user_agent: 'str') -> 'None':
        '''Use NoneCap solve User-Agent on submit (same curl session / TLS as challenge).'''

        ua = str(user_agent or '').strip()
        if ua:
            self.set_captcha_submit_user_agent(ua)

    def use_account_token(self, token: 'str') -> 'None':
        self.auth_token = str(token or '').strip().strip('"')

    def set_captcha_submit_user_agent(self, user_agent: 'str | None') -> 'None':
        self.captcha_submit_ua = str(user_agent or '').strip()

    def clear_captcha_submit_user_agent(self) -> 'None':
        self.captcha_submit_ua = ''

    def _effective_user_agent(self) -> 'str':
        return self.captcha_submit_ua or self.profile.user_agent

    def _base_headers(self, *, referer: 'str | None'=None, json_body: 'bool'=True) -> 'dict[str, str]':
        ua = self._effective_user_agent()
        ref = referer or DISCORD_REGISTER_URL
        register_page = ref.startswith('https://discord.com/register')
        headers = {'Accept': '*/*' if json_body else 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8', 'Accept-Language': self.profile.accept_language, 'Origin': 'https://discord.com', 'Referer': ref, 'User-Agent': ua, 'X-Super-Properties': build_x_super_properties_for_ua(self.profile, ua, register_page=register_page), 'X-Discord-Locale': 'en-US', 'X-Discord-Timezone': self.profile.timezone_id, 'Sec-Fetch-Dest': 'empty' if json_body else 'document', 'Sec-Fetch-Mode': 'cors' if json_body else 'navigate', 'Sec-Fetch-Site': 'same-origin'}
        if json_body:
            headers['Content-Type'] = 'application/json'
        major = _chrome_major_from_ua(ua, self.profile.chrome_major)
        headers['Sec-CH-UA'] = f'"Google Chrome";v="{major}", "Chromium";v="{major}", "Not_A Brand";v="24"'
        headers['Sec-CH-UA-Mobile'] = '?0'
        headers['Sec-CH-UA-Platform'] = '"Windows"'
        if self.auth_token:
            headers['Authorization'] = self.auth_token
        if self.fingerprint:
            headers['X-Fingerprint'] = self.fingerprint
        return headers

    @staticmethod
    def _apply_captcha_headers(headers: 'dict[str, str]', *, captcha_key: 'str | None'=None, captcha_session_id: 'str | None'=None, captcha_rqtoken: 'str | None'=None) -> 'None':
        if captcha_key:
            headers['X-Captcha-Key'] = captcha_key
        if captcha_session_id:
            headers['X-Captcha-Session-Id'] = captcha_session_id
        if captcha_rqtoken:
            headers['X-Captcha-Rqtoken'] = captcha_rqtoken

    @staticmethod
    def _captcha_body_fields(payload: 'dict', *, captcha_key: 'str | None'=None, captcha_rqtoken: 'str | None'=None) -> 'None':
        '''Optional legacy JSON fields (off by default — Discord prefers X-Captcha-* headers).'''

        if os.environ.get('LUNA_DISCORD_CAPTCHA_BODY', '').strip().lower() not in ('1', 'true', 'yes', 'on'):
            return
        if captcha_key:
            payload['captcha_key'] = captcha_key
        if captcha_rqtoken:
            payload['captcha_rqtoken'] = captcha_rqtoken

    def post_json(self, url: 'str', payload: 'dict', *, referer: 'str | None'=None, captcha_key: 'str | None'=None, captcha_session_id: 'str | None'=None, captcha_rqtoken: 'str | None'=None, timeout: 'int'=90):
        headers = self._base_headers(referer=referer)
        self._apply_captcha_headers(headers, captcha_key=captcha_key, captcha_session_id=captcha_session_id, captcha_rqtoken=captcha_rqtoken)
        self._captcha_body_fields(payload, captcha_key=captcha_key, captcha_rqtoken=captcha_rqtoken)
        resp = self.session.post(url, headers=headers, json=payload, timeout=timeout)
        try:
            body = resp.json()
        except Exception:
            body = {'raw': (resp.text or '')[:500], 'status_code': resp.status_code}
        if isinstance(body, dict):
            body['_http_status'] = resp.status_code
        return resp, body

    def _get_with_retries(self, url: 'str', headers: 'dict', *, attempts: 'int'=3, timeout: 'int'=60):
        last_exc = None
        for attempt in range(1, attempts + 1):
            try:
                pass
            except Exception as exc:
                last_exc = exc
                msg = str(exc).lower()
                transient = any((token in msg for token in ('ssl', 'curl: (35)', 'syscall', 'unexpected_eof', 'connection closed', 'timed out', 'timeout')))
                if not transient or attempt >= attempts:
                    raise
                emit('warning', 'PROXY', f'Discord connection dropped ({exc}) — retry {attempt}/{attempts - 1}…')
                time.sleep(min(2.0 * attempt, 6.0))
                continue
            return self.session.get(url, headers=headers, timeout=timeout)
        raise last_exc

    def warm_session(self) -> 'None':
        from discord_client_bootstrap import warm_anonymous_session
        warm_anonymous_session(self)

    def register(self, account, *, captcha_key: 'str | None'=None, captcha_session_id: 'str | None'=None, captcha_rqtoken: 'str | None'=None) -> 'tuple[dict, dict]':
        global_name = str(account.get('display_name') or account.get('username') or '').strip()
        payload = {'consent': True, 'date_of_birth': _dob_iso(account), 'email': str(account.get('email') or '').strip(), 'password': str(account.get('password') or ''), 'username': str(account.get('username') or '').strip(), 'global_name': global_name or None, 'invite': None, 'gift_code_sku_id': None, 'promotional_email_opt_in': True}
        headers = self._base_headers(referer=DISCORD_REGISTER_URL)
        self._apply_captcha_headers(headers, captcha_key=captcha_key, captcha_session_id=captcha_session_id, captcha_rqtoken=captcha_rqtoken)
        self._captcha_body_fields(payload, captcha_key=captcha_key, captcha_rqtoken=captcha_rqtoken)
        resp = self.session.post(DISCORD_REGISTER_API, headers=headers, json=payload, timeout=90)
        try:
            body = resp.json()
        except Exception:
            body = {'raw': (resp.text or '')[:500], 'status_code': resp.status_code}
        if isinstance(body, dict):
            body['_http_status'] = resp.status_code
        return body, dict(resp.headers)


def _captcha_fields_from_body(body: 'dict') -> 'dict':
    if not isinstance(body, dict):
        return {}
    return {'sitekey': str(body.get('captcha_sitekey') or body.get('sitekey') or '').strip(), 'rqdata': str(body.get('captcha_rqdata') or body.get('rqdata') or '').strip(), 'rqtoken': str(body.get('captcha_rqtoken') or body.get('rqtoken') or '').strip(), 'session_id': str(body.get('captcha_session_id') or '').strip()}

def _captcha_required(body: 'dict') -> 'bool':
    return _needs_captcha_solution(body)

def _needs_captcha_solution(body: 'dict') -> 'bool':
    if not isinstance(body, dict):
        return False
    fields = _captcha_fields_from_body(body)
    if fields.get('sitekey') or fields.get('rqdata'):
        return True
    ck = body.get('captcha_key')
    if isinstance(ck, list):
        return any((str(item) in ('captcha-required', 'invalid-response') for item in ck))
    return str(ck or '') in ('captcha-required', 'invalid-response')

def _captcha_invalid_response(body: 'dict') -> 'bool':
    if not isinstance(body, dict):
        return False
    ck = body.get('captcha_key')
    if isinstance(ck, list):
        return any(('invalid-response' in str(item) for item in ck))
    return 'invalid-response' in str(ck or '')

def _username_taken(body: 'dict') -> 'bool':
    if not isinstance(body, dict):
        return False
    errors = body.get('errors')
    if not isinstance(errors, dict):
        return False
    username_errors = errors.get('username')
    if not isinstance(username_errors, dict):
        return False
    for err in username_errors.get('_errors') or []:
        if not isinstance(err, dict):
            continue
        if err.get('code') == 'USERNAME_ALREADY_TAKEN':
            return True
    return False

def _log_proxy_exit_ip(client, label: 'str') -> 'None':
    if os.environ.get('LUNA_LOG_PROXY_IP', '1').strip().lower() in ('0', 'false', 'no', 'off'):
        return
    try:
        headers = client._base_headers(referer=DISCORD_REGISTER_URL, json_body=False)
        resp = client.session.get('https://api.ipify.org?format=json', headers=headers, timeout=20)
        ip = (resp.json() or {}).get('ip') or '?'
        emit('info', 'PROXY', f'{label}: exit IP {ip}')
        return
    except Exception as exc:
        emit('warning', 'PROXY', f'{label}: could not read exit IP ({exc})')

def _register_with_captcha_submit(client: 'DiscordApiSession', account, *, solve, session_id: 'str', rqtoken: 'str', solve_index: 'int', max_solves: 'int', sitekey: 'str') -> 'tuple[dict, dict]':
    '''Try captcha submit with NoneCap UA, then local Chrome UA (same token, same session).'''

    modes = []
    if str(solve.user_agent or '').strip():
        modes.append(('NoneCap User-Agent', solve.user_agent))
    modes.append(('local Chrome User-Agent', None))
    if os.environ.get('LUNA_CAPTCHA_SUBMIT_UA', '').strip().lower() == 'local':
        modes = [('local Chrome User-Agent', None)]
    elif os.environ.get('LUNA_CAPTCHA_SUBMIT_UA', '').strip().lower() == 'nonecap' and modes:
        modes = modes[:1]
    last_body = {}
    last_headers = {}
    for mode_label, ua in modes:
        client.restore_register_client_identity()
        if ua:
            client.set_captcha_submit_user_agent(ua)
        time.sleep(1.5)
        emit('info', 'DISCORD', f'POST /auth/register — submit captcha (solve {solve_index}/{max_solves}, {sitekey[:8]}…, {mode_label})')
        _log_proxy_exit_ip(client, f'Before captcha submit ({mode_label})')
        body, headers = client.register(account, captcha_key=solve.token, captcha_session_id=session_id or None, captcha_rqtoken=rqtoken or None)
        last_body = body if isinstance(body, dict) else {'raw': str(body)[:400]}
        last_headers = headers
        if isinstance(body, dict) and body.get('token'):
            return body, headers
        if _captcha_invalid_response(body):
            continue
        return body, headers
    return last_body, last_headers

def _rotate_username(account: 'dict', *, max_attempts: 'int'=8) -> 'bool':
    from account_builder import make_username_variant, username_to_display
    base = str(account.get('_username_base') or account.get('username') or '').strip()
    if not base:
        return False
    account['_username_base'] = base
    attempt = int(account.get('_username_attempt') or 0) + 1
    account['_username_attempt'] = attempt
    if attempt >= max_attempts:
        return False
    new_name = make_username_variant(base, attempt)
    account['username'] = new_name
    account['display_name'] = username_to_display(new_name)
    emit('warning', 'DISCORD', f'Username taken — retrying register as {new_name}')
    return True

def post_with_captcha_retries(client: 'DiscordApiSession', url: 'str', payload: 'dict', *, proxy, referer: 'str', attempts: 'int'=3, success_statuses: 'tuple[int, ...]'=(200, 204), step_label: 'str'='Discord API', captcha_page_url: 'str'=DISCORD_REGISTER_URL) -> 'tuple[dict, int]':
    '''POST JSON; solve hCaptcha via NoneCap when Discord returns a captcha challenge.'''

    from nonecap_api import solve_hcaptcha_for_discord
    captcha_token = None
    captcha_session_id = ''
    captcha_rqtoken = ''
    last_body = {}
    last_status = 0
    for attempt in range(1, attempts + 1):
        _check_stop()
        emit('info', 'DISCORD', f'{step_label} (attempt {attempt}/{attempts})')
        _resp, body = client.post_json(url, payload, referer=referer, captcha_key=captcha_token, captcha_session_id=captcha_session_id or None, captcha_rqtoken=captcha_rqtoken or None)
        last_body = body if isinstance(body, dict) else {'raw': str(body)[:400]}
        last_status = int(last_body.get('_http_status') or _resp.status_code)
        if last_status in success_statuses:
            return last_body, last_status
        if last_status == 429:
            wait = float(last_body.get('retry_after') or 30.0) + 1.0
            emit('warning', 'DISCORD', f'Rate limited on {step_label} — waiting {wait:.0f}s (Discord API phone/register cap)')
            time.sleep(min(wait, 180.0))
            continue
        if not _captcha_required(last_body):
            detail = json.dumps(last_body)[:400]
            raise RuntimeError(f'{step_label} failed (HTTP {last_status}): {detail}')
        fields = _captcha_fields_from_body(last_body)
        sitekey = fields.get('sitekey') or '4c672d35-0701-42b2-88c3-78380b0bb422'
        captcha_session_id = fields.get('session_id') or ''
        captcha_rqtoken = fields.get('rqtoken') or ''
        solve = solve_hcaptcha_for_discord(sitekey=sitekey, page_url=captcha_page_url, rqdata=fields.get('rqdata') or '', rqtoken=fields.get('rqtoken') or '', proxy_normalized=proxy if isinstance(proxy, dict) else None, user_agent=client.profile.user_agent)
        captcha_token = solve.token
        if solve.user_agent:
            client.apply_captcha_submit_identity(solve.user_agent)
        time.sleep(2.0)
        continue
    detail = json.dumps(last_body)[:400]
    raise RuntimeError(f'{step_label} failed after captcha retries (HTTP {last_status}): {detail}')

def run_api_registration(account=None, *, proxy=None, captcha_solver_enabled=True, verify_email=False, phone_verification=False, phone_country='US', save_fingerprint=False, humanize_profile_pic=False, profile_pics_folder='', task_index=1, task_count=1, browser_name='Brave', phone_verify_use_proxy=True, join_servers_enabled=False, server_invite_link=''):
    account = account or example_account()
    if phone_verification:
        if not str(account.get('password') or '').strip():
            raise RuntimeError('Phone verification requires the account password in API mode.')
    if humanize_profile_pic and not phone_verification:
        emit('warning', 'HUMANIZE', 'Add Profile Pictures requires phone verification in API mode so Chrome stays open for the settings UI.')
    elif humanize_profile_pic:
        emit('info', 'HUMANIZE', 'Profile picture will be set in Chrome after phone verification (User Settings UI).')
    if not captcha_solver_enabled:
        raise RuntimeError('Discord API registration requires Captcha solver enabled with NoneCap API key.')
    from captcha_provider import active_captcha_provider
    if active_captcha_provider() != 'NoneCap':
        raise RuntimeError('Discord API registration requires NoneCap (API tokens, not the browser extension).')
    emit('info', 'DISCORD', f'API registration for {account.get('email', '')}')
    if not proxy:
        emit('warning', 'DISCORD', 'API mode without proxy: Discord signup uses your home IP. NoneCap solves from its own network unless you enable proxies — captcha invalid-response is very likely. Browser registration works better with no proxy.')
    elif isinstance(proxy, dict):
        if str(proxy.get('type') or '').lower() == 'socks5':
            emit('info', 'PROXY', 'API mode using SOCKS5 for Discord + NoneCap (Nettify port 1080)')
    from proxy_config import (sticky_session_log_hint, sticky_session_source_note, with_sticky_proxy_session)
    raw_proxy = proxy if isinstance(proxy, dict) else None
    if raw_proxy:
        proxy = with_sticky_proxy_session(proxy, minutes=15)
    sticky_hint = sticky_session_log_hint(proxy)
    sticky_source = sticky_session_source_note(raw_proxy, proxy)
    if sticky_source == 'duplicate':
        emit('warning', 'PROXY', 'Proxy username has two -session- segments (Nettify + LUNA). Paste fresh lines from Nettify OR only -country-US- without session and let LUNA add one — not both.')
    elif sticky_source == 'luna' and sticky_hint:
        emit('info', 'PROXY', f'API register: LUNA added {sticky_hint} — same exit IP for Discord + NoneCap')
    elif sticky_source == 'nettify' and sticky_hint:
        emit('info', 'PROXY', f'API register: using Nettify sticky from your proxy line ({sticky_hint})')
    elif isinstance(proxy, dict):
        if str(proxy.get('username') or '') and not sticky_hint:
            emit('warning', 'PROXY', 'Proxy username has no sticky session — rotating IPs often cause Discord captcha invalid-response. In Nettify: Sticky + Rotation 10m, or let LUNA add -session-…-time-15.')
    client = DiscordApiSession(proxy=proxy)
    client.warm_session()
    last_body = {}
    registered = False
    max_captcha_solves = 4
    captcha_solves = 0
    register_round = 0
    while not registered:
        if not captcha_solves < max_captcha_solves:
            break
        register_round += 1
        _check_stop()
        client.restore_register_client_identity()
        emit('info', 'DISCORD', f'POST /auth/register — captcha challenge (round {register_round})')
        body, headers = client.register(account)
        last_body = body
        if isinstance(body, dict) and body.get('token'):
            token = str(body['token']).strip().strip('"')
            account['token'] = token
            account['status'] = 'valid'
            account.pop('_username_base', None)
            account.pop('_username_attempt', None)
            fp = headers.get('x-fingerprint') or headers.get('X-Fingerprint') or client.fingerprint
            if fp:
                account['fingerprint'] = str(fp).strip()
            emit('success', 'DISCORD', f'Account registered via Discord API as {account.get('username', '')}')
            registered = True
            client.restore_register_client_identity()
            break
        if isinstance(body, dict):
            if int(body.get('_http_status') or 0) == 429:
                wait = float(body.get('retry_after') or 3.0) + 0.5
                emit('warning', 'DISCORD', f'Rate limited — waiting {wait:.1f}s before retry')
                time.sleep(wait)
                continue
        if _username_taken(body):
            if _rotate_username(account):
                time.sleep(0.5)
                continue
            raise RuntimeError('Discord rejected every username variant (USERNAME_ALREADY_TAKEN). Try custom usernames or a different naming mode.')
        if not _needs_captcha_solution(body):
            message = json.dumps(body)[:400] if body else 'empty response'
            raise RuntimeError(f'Discord register failed (no token): {message}')
        _log_proxy_exit_ip(client, 'Before captcha challenge')
        fields = _captcha_fields_from_body(body)
        sitekey = fields.get('sitekey') or '4c672d35-0701-42b2-88c3-78380b0bb422'
        session_id = fields.get('session_id') or ''
        rqtoken = fields.get('rqtoken') or ''
        rqdata = fields.get('rqdata') or ''
        if not rqdata:
            emit('warning', 'DISCORD', 'Discord captcha challenge missing rqdata — solve may fail')
        from nonecap_api import solve_hcaptcha_for_discord
        solve = solve_hcaptcha_for_discord(sitekey=sitekey, rqdata=rqdata, rqtoken=rqtoken, proxy_normalized=proxy if isinstance(proxy, dict) else None, user_agent=client.profile.user_agent)
        captcha_solves += 1
        _log_proxy_exit_ip(client, 'After NoneCap solve (local curl session)')
        body, headers = _register_with_captcha_submit(client, account, solve=solve, session_id=session_id, rqtoken=rqtoken, solve_index=captcha_solves, max_solves=max_captcha_solves, sitekey=sitekey)
        last_body = body
        if isinstance(body, dict) and body.get('token'):
            token = str(body['token']).strip().strip('"')
            account['token'] = token
            account['status'] = 'valid'
            account.pop('_username_base', None)
            account.pop('_username_attempt', None)
            fp = headers.get('x-fingerprint') or headers.get('X-Fingerprint') or client.fingerprint
            if fp:
                account['fingerprint'] = str(fp).strip()
            emit('success', 'DISCORD', f'Account registered via Discord API as {account.get('username', '')}')
            registered = True
            client.restore_register_client_identity()
            break
        if _captcha_invalid_response(body):
            emit('warning', 'DISCORD', f'Discord rejected captcha (invalid-response) after solve {captcha_solves}/{max_captcha_solves}. Use a fresh Nettify sticky line (new -session- id) each run — reusing the same line burns the IP.')
            if captcha_solves >= 3:
                emit('info', 'DISCORD', 'Re-warming session before next challenge')
                client.restore_register_client_identity()
                client.warm_session()
            continue
        if _username_taken(body):
            if _rotate_username(account):
                continue
            raise RuntimeError('Discord rejected every username variant (USERNAME_ALREADY_TAKEN). Try custom usernames or a different naming mode.')
        message = json.dumps(body)[:400] if body else 'empty response'
        raise RuntimeError(f'Discord register failed after captcha submit: {message}')
    if not registered:
        if captcha_solves >= max_captcha_solves:
            raise RuntimeError(f'Discord kept rejecting captcha after {max_captcha_solves} NoneCap solves (invalid-response). Use a sticky proxy session (same exit IP for warm-up, NoneCap solve, and register submit). Nettify: …-country-US-session-XXXXXXXX-time-15 in the username. Try Browser registration if API signup keeps failing.')
        message = json.dumps(last_body)[:400]
        raise RuntimeError(f'Discord API registration failed: {message}')
    client.use_account_token(str(account.get('token') or ''))
    from discord_client_bootstrap import bootstrap_authenticated_session
    bootstrap_authenticated_session(client, proxy=proxy, phase='post-register')
    if verify_email and account.get('email_source') in ('luna_mail', 'cybertemp', 'own_mail', 'gmail_alias'):
        _verify_email_http(account, client)
        bootstrap_authenticated_session(client, proxy=proxy, phase='post-email')
    if phone_verification:
        import os
        from phone_verify_api import (api_phone_uses_http, run_api_phone_verification, run_browser_phone_verification)
        bootstrap_authenticated_session(client, proxy=proxy, phase='pre-phone')
        if api_phone_uses_http():
            run_api_phone_verification(account, client=client, proxy=proxy, country=phone_country or 'US')
        else:
            if proxy and not phone_verify_use_proxy:
                emit('warning', 'PHONE', 'Phone verify without proxy while signup used a proxy — tokens often invalidate. Enable “Use proxy for phone verification” for stability.')
            emit('info', 'PHONE', 'Discord API signup done — opening Chrome for phone verify' + (' (same proxy as registration)' if phone_verify_use_proxy and proxy else ' (no proxy)'))
            run_browser_phone_verification(account, browser_name=browser_name, proxy=proxy if phone_verify_use_proxy and proxy else None, country=phone_country or 'US', captcha_solver_enabled=captcha_solver_enabled, phone_verify_use_proxy=phone_verify_use_proxy, join_servers_enabled=join_servers_enabled, server_invite_link=server_invite_link, humanize_profile_pic=humanize_profile_pic, profile_pics_folder=profile_pics_folder)
    if save_fingerprint and account.get('fingerprint'):
        emit('info', 'DISCORD', 'x-fingerprint saved for output')
    return account

def _verify_email_http(account, client: 'DiscordApiSession') -> 'None':
    '''Open verification link with the same curl_cffi session/proxy as registration.'''

    email = str(account.get('email') or '').strip()
    source = account.get('email_source') or 'luna_mail'
    if source == 'cybertemp':
        from cybertemp_client import get_latest_message
        log_source = 'CYBERTEMP'
    elif source == 'own_mail':
        from own_domain_mail import get_latest_message
        log_source = 'OWNMAIL'
    elif source == 'gmail_alias':
        from gmail_alias_mail import get_latest_message
        log_source = 'GMAIL'
    else:
        from luna_mail import get_latest_message
        log_source = 'LUNAMAIL'
    emit('info', log_source, 'Waiting for verification email (API mode)')
    deadline = time.monotonic() + 180
    link = ''
    while time.monotonic() < deadline:
        _check_stop()
        message = get_latest_message(email)
        if message:
            link = str(message.get('verificationLink') or '').strip()
            if link:
                break
        time.sleep(4.0)
    if not link:
        emit('warning', log_source, 'No verification email received in time')
        return
    token = str(account.get('token') or '').strip().strip('"')
    client.use_account_token(token)
    headers = client._base_headers(referer=DISCORD_CHANNELS_ME, json_body=False)
    headers['Accept'] = '*/*'
    try:
        resp = client._get_with_retries(link, headers, timeout=90)
        if resp.status_code >= 400:
            emit('warning', log_source, f'Verification link returned HTTP {resp.status_code}')
            return
        emit('success', log_source, 'Verification link opened via API (same session/proxy as signup)')
        return
    except Exception as exc:
        emit('warning', log_source, f'Verification request failed: {exc}')

