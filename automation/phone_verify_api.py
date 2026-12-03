'''Phone verification after Discord API signup (HTTP or Chrome fallback).'''

from __future__ import annotations
import asyncio
import json
import os
import tempfile
import time
from discord_register import emit
from discord_register_api import (DISCORD_CHANNELS_ME, DISCORD_PHONE_VERIFY, DISCORD_USER_ME, DISCORD_USER_PHONE, DiscordApiSession, post_with_captcha_retries)
from phone_format import format_e164_from_order
from session_control import should_stop
from sms_provider import (SMS_WAIT_TIMEOUT_SECONDS, active_phone_provider, cancel_order, complete_order, provider_error_type, provider_log_source, purchase_discord_number, wait_for_sms_code)
PHONE_CAPTCHA_URL = 'https://discord.com/channels/@me'
MAX_PHONE_NUMBER_ATTEMPTS = 2

def api_phone_uses_http() -> 'bool':
    '''Default: Chrome phone flow (SMSPool-friendly). Set LUNA_API_PHONE_MODE=http to force REST.'''

    mode = (os.environ.get('LUNA_API_PHONE_MODE') or 'browser').strip().lower()
    return mode in ('http', 'api', 'rest')

def _check_stop():
    if should_stop():
        from discord_register import SessionStopped
        raise SessionStopped('Stopped by user')

def _is_invalid_phone_error(exc: 'BaseException') -> 'bool':
    text = str(exc)
    return '50022' in text or 'Invalid phone number' in text

def _send_phone_sms_request(client, phone: 'str', proxy, *, step_label: 'str') -> 'None':
    post_with_captcha_retries(client, DISCORD_USER_PHONE, {'phone': phone, 'change_phone_reason': 'user_action_required'}, proxy=proxy, referer=DISCORD_CHANNELS_ME, success_statuses=(204,), step_label=step_label, captcha_page_url=PHONE_CAPTCHA_URL)

def run_api_phone_verification(account, *, client: 'DiscordApiSession', proxy=None, country: 'str'='US') -> 'bool':
    token = str(account.get('token') or '').strip().strip('"')
    password = str(account.get('password') or '')
    if not token or not password:
        raise RuntimeError('Phone verification requires account token and password.')
    client.use_account_token(token)
    emit('info', 'PHONE', 'API mode: linking phone via Discord REST (strict — may reject SMSPool)')
    time.sleep(2.0)
    client.session.get(DISCORD_CHANNELS_ME, headers=client._base_headers(referer=DISCORD_CHANNELS_ME), timeout=60)
    client.session.get(DISCORD_USER_ME, headers=client._base_headers(referer=DISCORD_CHANNELS_ME), timeout=60)
    log_source = provider_log_source()
    provider_name = active_phone_provider()
    order = None
    phone = ''
    last_error = None
    for number_attempt in range(1, MAX_PHONE_NUMBER_ATTEMPTS + 1):
        _check_stop()
        emit('info', log_source, f'Ordering Discord number from {provider_name} (REST try {number_attempt}/{MAX_PHONE_NUMBER_ATTEMPTS})')
        ProviderError = provider_error_type()
        try:
            order = purchase_discord_number(country)
        except ProviderError as error:
            raise RuntimeError(str(error)) from error
        phone = format_e164_from_order(order, country_iso=country)
        emit('info', log_source, f'Using number ending in {phone[-4:]} (E.164 length {len(phone)})')
        try:
            _send_phone_sms_request(client, phone, proxy, step_label='POST /users/@me/phone (send SMS)')
            last_error = None
            break
        except RuntimeError as error:
            last_error = error
            cancel_order(order['order_id'])
            order = None
            if _is_invalid_phone_error(error):
                emit('warning', 'PHONE', 'Discord REST rejected this number (50022). Waiting 25s before another line…')
                time.sleep(25.0)
            continue
    if not order or not phone:
        raise RuntimeError('Discord REST phone verify failed (50022 / rate limit). Use default browser phone (unset LUNA_API_PHONE_MODE or set browser).') from last_error
    emit('info', log_source, 'Waiting for SMS verification code')
    ProviderError = provider_error_type()
    try:
        code = wait_for_sms_code(order['order_id'], SMS_WAIT_TIMEOUT_SECONDS, 4)
    except ProviderError as error:
        cancel_order(order['order_id'])
        raise RuntimeError(str(error)) from error
    _resp, verify_body = client.post_json(DISCORD_PHONE_VERIFY, {'phone': phone, 'code': str(code).strip()}, referer=DISCORD_CHANNELS_ME)
    status = int(verify_body.get('_http_status') or _resp.status_code)
    if status != 200:
        cancel_order(order['order_id'])
        raise RuntimeError(f'Phone code verify failed (HTTP {status}): {json.dumps(verify_body)[:400]}')
    phone_token = str(verify_body.get('token') or '').strip()
    if not phone_token:
        cancel_order(order['order_id'])
        raise RuntimeError(f'Discord did not return phone_token: {json.dumps(verify_body)[:300]}')
    post_with_captcha_retries(client, DISCORD_USER_PHONE, {'phone_token': phone_token, 'password': password, 'change_phone_reason': 'user_action_required'}, proxy=proxy, referer=DISCORD_CHANNELS_ME, success_statuses=(204,), step_label='POST /users/@me/phone (finalize)', captcha_page_url=PHONE_CAPTCHA_URL)
    complete_order(order['order_id'])
    emit('success', 'PHONE', 'Phone verification completed via API')
    return True

async def _browser_phone_async(account, *, browser_name: 'str'='Brave', proxy=None, country: 'str'='US', captcha_solver_enabled: 'bool'=True, join_servers_enabled: 'bool'=False, server_invite_link: 'str'='', humanize_profile_pic: 'bool'=False, profile_pics_folder: 'str'=''):
    from browser_stealth import (apply_page_stealth, enrich_truedriver_start_kwargs, prime_browser_locale)
    from luna_runtime import find_browser_executable
    from phone_verify import run_phone_verification
    from token_login import inject_discord_token
    engine = 'Brave' if browser_name == 'Brave' else 'Chromium'
    executable = find_browser_executable(engine)
    if not executable:
        label = 'Brave' if engine == 'Brave' else 'Chrome'
        raise RuntimeError(f'{label} was not found. Install the browser for phone verify.')
    browser_args = []
    if captcha_solver_enabled:
        from captcha_provider import uses_nonecap_extension, uses_nopecha_extension
        if uses_nopecha_extension():
            from nopecha_extension import build_captcha_browser_args
            browser_args, _ = build_captcha_browser_args(True)
        elif uses_nonecap_extension():
            from nonecap_extension import build_captcha_browser_args
            browser_args, _ = build_captcha_browser_args(True)
    label = 'Brave' if engine == 'Brave' else 'Chrome'
    if proxy:
        emit('info', 'PHONE', f'Opening {label} for SMSPool phone verify (same flow as Browser registration)')
    else:
        emit('info', 'PHONE', f'Opening {label} for phone verify without proxy (direct IP — faster; signup still used your task proxy if enabled)')
    profile_dir = tempfile.mkdtemp(prefix='luna-api-phone-')
    start_kwargs = {'headless': False, 'browser_executable_path': executable, 'browser_args': browser_args or None, 'user_data_dir': profile_dir}
    proxy_forwarder = None
    if proxy:
        from proxy_config import normalize_proxy, proxy_log_label
        from luna_proxy_auth import (chrome_proxy_bypass_arg, chrome_proxy_extra_args, resolve_chrome_proxy)
        norm = normalize_proxy(proxy) if not isinstance(proxy, dict) else proxy
        if isinstance(norm, dict):
            norm, proxy_forwarder = resolve_chrome_proxy(norm)
            start_kwargs['proxy'] = norm
            using_relay = proxy_forwarder is not None
            start_kwargs['browser_args'] = [*(browser_args or []), chrome_proxy_bypass_arg(), *chrome_proxy_extra_args(using_local_relay=using_relay)]
            emit('info', 'PROXY', f'Phone browser proxy: {proxy_log_label(norm)}')
    from browser_stealth import start_truedriver_browser
    stealth_profile = enrich_truedriver_start_kwargs(start_kwargs, executable)
    browser = await start_truedriver_browser(start_kwargs, emit=emit, log_source='PHONE')
    try:
        await prime_browser_locale(browser, stealth_profile)
        if proxy:
            if not proxy_forwarder:
                from luna_proxy_auth import ensure_luna_proxy_auth
                await ensure_luna_proxy_auth(browser)
        page = await browser.get('https://discord.com/login')
        await apply_page_stealth(page, stealth_profile)
        token = str(account.get('token') or '').strip().strip('"')
        await inject_discord_token(page, token)
        await asyncio.sleep(6)
        invite_link = str(server_invite_link or '').strip()
        if join_servers_enabled and invite_link:
            from server_join import join_discord_server_pre_phone
            await join_discord_server_pre_phone(page, invite_link)
        await run_phone_verification(page, account, country=country)
        if join_servers_enabled and invite_link:
            from server_join import join_discord_server_post_phone
            await join_discord_server_post_phone(page, invite_link)
        if humanize_profile_pic:
            from profile_avatar_ui import apply_profile_avatar_if_enabled
            try:
                pic_name = await apply_profile_avatar_if_enabled(page, enabled=True, profile_pics_folder=profile_pics_folder)
                if pic_name:
                    account['profile_pic'] = pic_name
            except Exception as error:
                emit('error', 'HUMANIZE', f'Profile picture upload failed: {error}')
    except Exception:
        pass
    try:
        await browser.stop()
    except Exception:
        pass
    if proxy_forwarder:
        from luna_proxy_auth import stop_local_proxy_forward
        stop_local_proxy_forward(proxy_forwarder)

def run_browser_phone_verification(account, *, browser_name: 'str'='Brave', proxy=None, country: 'str'='US', captcha_solver_enabled: 'bool'=True, phone_verify_use_proxy: 'bool'=True, join_servers_enabled: 'bool'=False, server_invite_link: 'str'='', humanize_profile_pic: 'bool'=False, profile_pics_folder: 'str'='') -> 'bool':
    asyncio.run(_browser_phone_async(account, browser_name=browser_name, proxy=proxy, country=country, captcha_solver_enabled=captcha_solver_enabled, join_servers_enabled=join_servers_enabled, server_invite_link=server_invite_link, humanize_profile_pic=humanize_profile_pic, profile_pics_folder=profile_pics_folder))
    return True

