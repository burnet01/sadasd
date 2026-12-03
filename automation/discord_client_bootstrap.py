'''
Post-register Discord client bootstrap for API mode.

Mimics a real client opening after login: REST @me/settings chain + brief Gateway
(HELLO → IDENTIFY → READY → heartbeat) on the same proxy as registration.
'''

from __future__ import annotations
import json
import os
import random
import time
from typing import Any
from urllib.parse import urlparse
from discord_register import emit
GATEWAY_WS = 'wss://gateway.discord.gg/?v=9&encoding=json'
DISCORD_GATEWAY_HTTP = 'https://discord.com/api/v9/gateway'
DISCORD_LOCATION_METADATA = 'https://discord.com/api/v9/auth/location-metadata'
DISCORD_SETTINGS = 'https://discord.com/api/v9/users/@me/settings'
DISCORD_BILLING_COUNTRY = 'https://discord.com/api/v9/users/@me/billing/country-code'
DISCORD_CHANNELS_ME = 'https://discord.com/channels/@me'
DISCORD_USER_ME = 'https://discord.com/api/v9/users/@me'

def _env_on(name: 'str', default: 'str'='1') -> 'bool':
    return os.environ.get(name, default).strip().lower() not in ('0', 'false', 'no', 'off')

def http_bootstrap_enabled() -> 'bool':
    return _env_on('LUNA_API_HTTP_BOOTSTRAP', '1')

def gateway_bootstrap_enabled() -> 'bool':
    return _env_on('LUNA_API_GATEWAY_BOOTSTRAP', '1')

def _client_build_number() -> 'int':
    from discord_register_api import _client_build_number as fn
    return fn()

def _gateway_properties(profile) -> 'dict[str, Any]':
    return {'os': 'Windows', 'browser': 'Chrome', 'device': '', 'system_locale': 'en-US', 'browser_user_agent': profile.user_agent, 'browser_version': profile.chrome_full, 'os_version': '10', 'referrer': 'https://discord.com/register', 'referring_domain': 'discord.com', 'referrer_current': '', 'referring_domain_current': 'discord.com', 'release_channel': 'stable', 'client_build_number': _client_build_number(), 'client_event_source': None}

def _proxy_ws_kwargs(proxy_normalized: 'dict | None') -> 'dict[str, Any]':
    if not isinstance(proxy_normalized, dict):
        return {}
    server = str(proxy_normalized.get('server') or '')
    user = str(proxy_normalized.get('username') or '')
    pwd = str(proxy_normalized.get('password') or '')
    if '://' in server:
        server = server.split('://', 1)[1]
    if not server:
        return {}
    if '@' in server:
        auth, hostport = server.rsplit('@', 1)
        if ':' in auth:
            user, pwd = auth.split(':', 1)
        server = hostport
    host, _, port = server.partition(':')
    kwargs = {'http_proxy_host': host, 'http_proxy_port': int(port or '8080')}
    if user:
        kwargs['http_proxy_auth'] = user, pwd
    return kwargs

def gateway_brief_online(token: 'str', profile, *, proxy_normalized: 'dict | None'=None, timeout: 'float'=28.0) -> 'bool':
    '''Connect to Gateway, IDENTIFY as the web client, wait for READY, send one heartbeat.'''

    try:
        import websocket
    except ImportError:
        emit('warning', 'DISCORD', 'Gateway bootstrap skipped (install websocket-client — run Repair setup in Token Gen Settings)')
        return False
    token = str(token or '').strip().strip('"')
    if not token:
        return False
    ws = None
    try:
        header = [f'User-Agent: {profile.user_agent}', 'Origin: https://discord.com']
        ws_kwargs = {'header': header, 'timeout': min(timeout, 30.0), **_proxy_ws_kwargs(proxy_normalized)}
        ws = websocket.create_connection(GATEWAY_WS, **ws_kwargs)
        raw = ws.recv()
        hello = json.loads(raw)
        if hello.get('op') != 10:
            emit('warning', 'DISCORD', f'Gateway unexpected HELLO op={hello.get('op')}')
            if ws is not None:
                try:
                    ws.close()
                except Exception:
                    pass
                return False
            return False
    except Exception as exc:
        emit('warning', 'DISCORD', f'Gateway bootstrap failed ({exc})')
    try:
        heartbeat_ms = float((hello.get('d') or {}).get('heartbeat_interval') or 41250)
        heartbeat_sec = max(heartbeat_ms / 1000.0, 1.0)
        identify = {'op': 2, 'd': {'token': token, 'capabilities': 16381, 'properties': _gateway_properties(profile), 'compress': False, 'client_state': {'guild_versions': {}}, 'presence': {'status': 'online', 'since': 0, 'activities': [], 'afk': False}}}
        ws.send(json.dumps(identify))
        deadline = time.monotonic() + 18.0
        ready = False
        while time.monotonic() < deadline:
            msg = json.loads(ws.recv())
            op = msg.get('op')
            if op == 0 and msg.get('t') == 'READY':
                ready = True
                break
            if op == 9:
                emit('warning', 'DISCORD', 'Gateway Invalid Session during bootstrap')
                if ws is not None:
                    try:
                        ws.close()
                    except Exception:
                        pass
                    return False
                return False
            if op == 1:
                ws.send(json.dumps({'op': 1, 'd': msg.get('d')}))
            if op == 7:
                emit('warning', 'DISCORD', 'Gateway requested reconnect during bootstrap')
                if ws is not None:
                    try:
                        ws.close()
                    except Exception:
                        pass
                    return False
                return False
    except Exception as exc:
        emit('warning', 'DISCORD', f'Gateway bootstrap failed ({exc})')
    try:
        if not ready:
            emit('warning', 'DISCORD', 'Gateway bootstrap timed out before READY')
            if ws is not None:
                try:
                    ws.close()
                except Exception:
                    pass
                return False
            return False
    except Exception as exc:
        emit('warning', 'DISCORD', f'Gateway bootstrap failed ({exc})')
    try:
        ws.send(json.dumps({'op': 1, 'd': None}))
        wait = min(heartbeat_sec, 4.5) + random.uniform(0.2, 0.8)
        time.sleep(wait)
    except Exception as exc:
        emit('warning', 'DISCORD', f'Gateway bootstrap failed ({exc})')
    try:
        ws.settimeout(2.0)
        ws.recv()
    except Exception:
        pass
    if ws is not None:
        try:
            ws.close()
        except Exception:
            pass
        return True
    return True

def _jitter(seconds: 'float') -> 'None':
    if seconds <= 0:
        return
    time.sleep(seconds + random.uniform(0.05, 0.35))

def bootstrap_authenticated_session(client, *, proxy=None, phase: 'str'='post-register') -> 'None':
    '''
    Run authenticated REST warm-up + optional Gateway on the same curl_cffi session/proxy.
    '''

    token = str(getattr(client, 'auth_token', '') or '').strip()
    if not token:
        emit('warning', 'DISCORD', f'Session bootstrap skipped ({phase}): no token on client')
        return
    emit('info', 'DISCORD', f'API mode: client bootstrap ({phase}) — cookies + Gateway')
    referer = DISCORD_CHANNELS_ME
    if http_bootstrap_enabled():
        steps = [(DISCORD_USER_ME, referer), (DISCORD_SETTINGS, referer), (DISCORD_BILLING_COUNTRY, referer)]
        for url, ref in steps:
            try:
                headers = client._base_headers(referer=ref)
                client._get_with_retries(url, headers, timeout=45)
                _jitter(0.35)
            except Exception as exc:
                emit('warning', 'DISCORD', f'Bootstrap GET skipped ({urlparse(url).path}): {exc}')
                continue
        try:
            headers = client._base_headers(referer=referer, json_body=False)
            client._get_with_retries(DISCORD_GATEWAY_HTTP, headers, timeout=30)
        except Exception:
            pass
    if gateway_bootstrap_enabled():
        if gateway_brief_online(token, client.profile, proxy_normalized=proxy if isinstance(proxy, dict) else None):
            emit('success', 'DISCORD', 'Gateway READY — session looks like a logged-in client')
        _jitter(0.5)
    settle = float(os.environ.get('LUNA_POST_REGISTER_SETTLE', '2.0') or '2.0')
    if phase in ('post-register', 'post-email'):
        _jitter(settle)
        return
    if phase == 'pre-phone':
        _jitter(1.0)

def warm_anonymous_session(client) -> 'None':
    '''Extra anonymous warm-up before POST /auth/register (same session cookies).'''

    from discord_register_api import DISCORD_EXPERIMENTS, DISCORD_REGISTER_URL
    emit('info', 'DISCORD', 'API mode: warming Discord session (cookies + fingerprint)')
    headers_html = client._base_headers(referer=DISCORD_REGISTER_URL, json_body=False)
    client._get_with_retries(DISCORD_REGISTER_URL, headers_html, timeout=60)
    _jitter(0.45)
    headers = client._base_headers(referer=DISCORD_REGISTER_URL)
    resp = client._get_with_retries(DISCORD_EXPERIMENTS, headers, timeout=60)
    fp = resp.headers.get('x-fingerprint') or resp.headers.get('X-Fingerprint')
    if fp:
        client.fingerprint = str(fp).strip()
        emit('info', 'DISCORD', 'Captured X-Fingerprint for register request')
    assign = resp.headers.get('x-fingerprint-assignment') or ''
    if assign and not client.fingerprint:
        import re
        match = re.search('"fingerprint"\\s*:\\s*"([^"]+)"', assign)
        if match:
            client.fingerprint = match.group(1)
    try:
        client._get_with_retries(DISCORD_LOCATION_METADATA, headers, timeout=45)
    except Exception:
        pass
    _jitter(0.3)

