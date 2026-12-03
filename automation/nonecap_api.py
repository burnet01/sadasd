'''NoneCap REST API — hCaptcha tokens for Discord API registration (no browser extension).'''

from __future__ import annotations
import json
import os
from dataclasses import dataclass
NONECAP_SOLVE_URL = 'https://api.nonecap.com/v1/solves'

@dataclass(frozen=True)
class NoneCapSolveResult:
    token: 'str'
    user_agent: 'str'

def _emit(level, source, message):
    print(json.dumps({'type': 'log', 'level': level, 'source': source, 'message': message}), flush=True)

def proxy_url_for_nonecap(normalized) -> 'str':
    '''Nettify-style dict → NoneCap proxy URL string (http or socks5).'''

    from proxy_config import proxy_url_from_normalized
    return proxy_url_from_normalized(normalized)

def solve_hcaptcha_for_discord(*, sitekey: 'str', page_url: 'str'='https://discord.com/register', rqdata: 'str'='', rqtoken: 'str'='', proxy_normalized=None, api_key: 'str'='', wait_seconds: 'int'=120, user_agent: 'str'='') -> 'NoneCapSolveResult':
    '''
    Return hCaptcha response token (P1_…) via NoneCap API.
    Uses hcaptcha_enterprise when rqdata is present (Discord register).

    NoneCap assigns its own browser identity per solve — use ``result.user_agent``
    on the Discord request that submits ``result.token`` (see NoneCap API docs).
    '''

    api_key = str(api_key or os.environ.get('LUNA_NONECAP_API_KEY') or '').strip()
    if not api_key:
        raise RuntimeError('NoneCap API key is required for Discord API registration.')
    sitekey = str(sitekey or '').strip()
    if not sitekey:
        raise RuntimeError('Discord did not return a captcha sitekey.')
    solve_type = 'hcaptcha_enterprise' if str(rqdata or '').strip() else 'hcaptcha'
    body = {'type': solve_type, 'sitekey': sitekey, 'url': page_url}
    rqdata = str(rqdata or '').strip()
    if rqdata:
        body['rqdata'] = rqdata
    rqtoken = str(rqtoken or '').strip()
    if rqtoken:
        body['rqtoken'] = rqtoken
    proxy_url = proxy_url_for_nonecap(proxy_normalized) if proxy_normalized else ''
    if proxy_url:
        body['proxy'] = proxy_url
    wait = max(10, min(int(wait_seconds), 90))
    url = f'{NONECAP_SOLVE_URL}?wait={wait}'
    headers = {'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json', 'User-Agent': 'LUNA-Token-Gen/1.0'}
    _emit('info', 'CAPTCHA', f'NoneCap API solving {solve_type} (wait {wait}s, same proxy as register when set)')
    try:
        from curl_cffi import requests as curl_requests
        from browser_stealth import build_stealth_profile, _curl_impersonate_target
        profile = build_stealth_profile()
        impersonate = _curl_impersonate_target(profile.chrome_major)
        response = curl_requests.post(url, json=body, headers=headers, timeout=wait + 30, impersonate=impersonate)
        if response.status_code >= 400:
            detail = (response.text or '')[:400]
            raise RuntimeError(f'NoneCap API error ({response.status_code}): {detail}')
        payload = response.json()
    except RuntimeError:
        raise
    except ImportError as exc:
        raise RuntimeError('NoneCap API requires curl_cffi (run Repair setup in Token Gen Settings).') from exc
    except Exception as exc:
        raise RuntimeError(f'NoneCap API unreachable: {exc}') from exc
    token = payload.get('token') or payload.get('solution') or (payload.get('solve') or {}).get('token') or ''
    token = str(token).strip()
    if not token:
        if isinstance(payload.get('data'), dict):
            token = str(payload['data'].get('token') or '').strip()
    if not token:
        raise RuntimeError(f'NoneCap returned no token: {json.dumps(payload)[:300]}')
    solve_ua = ''
    for candidate in payload.get('user_agent'), (payload.get('solve') or {}).get('user_agent') if isinstance(payload.get('solve'), dict) else None, (payload.get('data') or {}).get('user_agent') if isinstance(payload.get('data'), dict) else None:
        text = str(candidate or '').strip()
        if not text:
            continue
        solve_ua = text
        break
    if not solve_ua:
        solve_ua = str(user_agent or os.environ.get('LUNA_DISCORD_USER_AGENT') or '').strip()
    _emit('success', 'CAPTCHA', 'NoneCap API returned hCaptcha token')
    if solve_ua:
        _emit('info', 'CAPTCHA', 'Discord submit will use NoneCap solve User-Agent (required for enterprise)')
    return NoneCapSolveResult(token=token, user_agent=solve_ua)

