'''Reliable HTTP proxy auth + connectivity checks for truedriver/Chrome.'''

from __future__ import annotations
import json
import os
import socket
import urllib.error
import urllib.request
from proxy_config import normalize_proxy
from ssl_bundle import (build_https_opener, get_ssl_context, install_urllib_ssl_bundle, secure_urlopen)
install_urllib_ssl_bundle()

def emit(level, source, message):
    print(json.dumps({'type': 'log', 'level': level, 'source': source, 'message': message}), flush=True)

def _proxy_auth_from_normalized(proxy):
    if isinstance(proxy, dict):
        user = str(proxy.get('username') or '')
        pwd = str(proxy.get('password') or '')
        if user or pwd:
            return {'username': user, 'password': pwd}

def proxy_tcp_probe(proxy, timeout=8.0):
    '''Return (ok, message). Checks that the proxy host:port accepts TCP.'''

    normalized = normalize_proxy(proxy) if not isinstance(proxy, dict) else proxy
    if not isinstance(normalized, dict):
        return (False, 'Proxy line is not parsed — fix format before running.')
    server = str(normalized.get('server') or '')
    if ':' not in server:
        return False, f"Invalid proxy server '{server}'"
    host, port_str = server.rsplit(':', 1)
    try:
        port = int(port_str)
    except ValueError:
        return False, f"Invalid proxy port '{port_str}'"
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
    except OSError as exc:
        try:
            return False, f'Cannot reach proxy {host}:{port} ({exc}). Check firewall/VPN, Nettify plan status, and that HTTP port 8080 is open on your network.'
        finally:
            sock.close()
    sock.close()
    return True, f'TCP OK {host}:{port}'

def _socks5_urllib_open(normalized, url, *, timeout=60.0, headers=None):
    '''Open URL through SOCKS5 proxy dict (for preflight).'''

    import socket as std_socket
    import socks
    server = str(normalized.get('server') or '')
    user = str(normalized.get('username') or '')
    pwd = str(normalized.get('password') or '')
    if '://' in server:
        _, server = server.split('://', 1)
    host, port_str = server.rsplit(':', 1)
    port = int(port_str)
    old_socket = std_socket.socket
    socks.set_default_proxy(socks.SOCKS5, host, port, True, user, pwd)
    std_socket.socket = socks.socksocket
    try:
        req = urllib.request.Request(url, headers=headers or {'User-Agent': 'LUNA-Proxy-Probe/1.0'})
    finally:
        std_socket.socket = old_socket
        socks.set_default_proxy()
    return secure_urlopen(req, timeout=timeout)

def proxy_http_probe(proxy, timeout=25.0):
    '''Return (ok, message). Tunnels HTTPS via the proxy with basic auth.'''

    from urllib.parse import quote
    normalized = normalize_proxy(proxy) if not isinstance(proxy, dict) else proxy
    if not isinstance(normalized, dict):
        return (False, 'Proxy not parsed')
    ptype = str(normalized.get('type') or 'http').lower()
    if ptype == 'socks5':
        browser_headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36', 'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'}
        try:
            with _socks5_urllib_open(normalized, 'https://api.ipify.org?format=json', timeout=timeout) as response:
                ipify_detail = response.read(128).decode('utf-8', errors='replace')[:80]
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return False, f'SOCKS5 login or tunnel failed ({exc}). Check port 1080 and Nettify credits.'
        try:
            with _socks5_urllib_open(normalized, 'https://discord.com/register', timeout=max(timeout, 60.0), headers=browser_headers) as response:
                return True, f'SOCKS5 OK via proxy — Discord reachable (HTTP {response.status})'
        except urllib.error.HTTPError as exc:
            if exc.code in (200, 301, 302, 403):
                return True, f'SOCKS5 OK — Discord edge HTTP {exc.code}'
            return True, f'SOCKS5 OK (ipify) — Discord HTTP {exc.code}'
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return True, f'SOCKS5 OK (ipify) — {ipify_detail}; Discord slow/failed ({exc})'
    server = str(normalized.get('server') or '')
    user = str(normalized.get('username') or '')
    pwd = str(normalized.get('password') or '')
    host_port = server
    if '://' in host_port:
        _, host_port = host_port.split('://', 1)
    proxy_url = f'http://{quote(user, safe='')}:{quote(pwd, safe='')}@{host_port}'
    opener = build_https_opener(urllib.request.ProxyHandler({'http': proxy_url, 'https': proxy_url}))
    test_urls = ('https://api.ipify.org?format=json', 'https://discord.com/register')
    browser_headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36', 'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8', 'Accept-Language': 'en-US,en;q=0.9'}
    ipify_detail = None
    discord_error = None
    for url in test_urls:
        try:
            with opener.open(urllib.request.Request(url, headers=browser_headers if 'discord.com' in url else {'User-Agent': 'LUNA-Proxy-Probe/1.0'}), timeout=timeout if 'discord.com' not in url else max(timeout, 60.0)) as response:
                snippet = response.read(256).decode('utf-8', errors='replace')
                if 'discord.com' in url:
                    return True, f'HTTP OK via proxy ({url}) — Discord reachable (HTTP {response.status})'
                ipify_detail = snippet[:80]
        except urllib.error.HTTPError as exc:
            if 'discord.com' in url and exc.code in (200, 301, 302, 403):
                pass
            continue
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if 'discord.com' in url:
                discord_error = exc
            elif not ipify_detail:
                pass
            continue
    if ipify_detail:
        if discord_error:
            return True, f'HTTP OK via proxy (ipify) — {ipify_detail}; Discord slow/failed ({discord_error}) — retry or use LUNA (longer timeout)'
        return True, f'HTTP OK via proxy (ipify) — {ipify_detail}'
    return (False, 'Proxy HTTP probe failed')

def chrome_proxy_bypass_arg():
    '''Keep local traffic off the residential proxy.'''

    return '--proxy-bypass-list=<-loopback>'

def chrome_proxy_launch(normalized):
    '''
    Deprecated helper — pass the normalized dict as truedriver ``proxy=`` instead.
    Chrome rejects user:pass in --proxy-server (ERR_NO_SUPPORTED_PROXIES); truedriver
    sets host:port only and supplies credentials via CDP Fetch.
    '''

    if not isinstance(normalized, dict):
        return None, None, normalized
    server = str(normalized.get('server') or '').strip()
    if not server:
        return None, None, normalized
    return None, chrome_proxy_bypass_arg(), normalized

def run_proxy_preflight(proxy_line):
    '''Log probe results; return True if HTTP probe succeeds.'''

    emit('info', 'PROXY', 'Testing proxy before opening Discord…')
    tcp_ok, tcp_msg = proxy_tcp_probe(proxy_line)
    emit('info' if tcp_ok else 'warning', 'PROXY', tcp_msg)
    if not tcp_ok:
        return False
    http_ok, http_msg = proxy_http_probe(proxy_line)
    emit('info' if http_ok else 'error', 'PROXY', http_msg)
    return http_ok

def chrome_proxy_extra_args(*, using_local_relay=False):
    '''Chrome flags for proxy sessions. Keep HTTP/2 on direct path (faster page loads).'''

    args = ['--disable-quic']
    if using_local_relay:
        args.append('--disable-http2')
    return tuple(args)

def _start_local_relay(normalized):
    '''Python relay on 127.0.0.1 — use only for SOCKS5 or when direct CDP auth fails.'''

    user = str(normalized.get('username') or '')
    pwd = str(normalized.get('password') or '')
    server = str(normalized.get('server') or '')
    host, port_str = server.rsplit(':', 1)
    port = int(port_str)
    ptype = str(normalized.get('type') or 'http').lower()
    if ptype == 'socks5':
        from local_auth_proxy import LocalSocks5Forwarder
        forwarder = LocalSocks5Forwarder(host, port, user, pwd)
        local_port = forwarder.start()
        chrome_proxy = {'server': f'127.0.0.1:{local_port}', 'type': 'socks5'}
        emit('info', 'PROXY', f'Local SOCKS5 relay 127.0.0.1:{local_port} → {host}:{port} (slower — Chrome cannot SOCKS-auth Nettify directly)')
        return chrome_proxy, forwarder
    from local_auth_proxy import LocalAuthProxyForwarder
    forwarder = LocalAuthProxyForwarder(host, port, user, pwd)
    local_port = forwarder.start()
    chrome_proxy = {'server': f'127.0.0.1:{local_port}', 'type': 'http'}
    emit('info', 'PROXY', f'Local HTTP relay 127.0.0.1:{local_port} → {host}:{port} (fallback — set LUNA_PROXY_MODE=direct if you do not need this)')
    return chrome_proxy, forwarder

def resolve_chrome_proxy(normalized):
    '''
    Return (proxy_dict_for_chrome, forwarder_or_none).

    Default (auto): HTTP Nettify → direct Chrome + CDP auth (fastest).
    SOCKS5 → local relay (Chrome has no SOCKS user/pass without relay).
    LUNA_PROXY_MODE=direct | relay | auto
    Legacy: LUNA_PROXY_LOCAL_FORWARD=1 forces relay for HTTP too.
    '''

    if not isinstance(normalized, dict):
        return normalized, None
    user = str(normalized.get('username') or '')
    if user:
        if ':' not in str(normalized.get('server') or ''):
            return normalized, None
    ptype = str(normalized.get('type') or 'http').lower()
    mode = os.environ.get('LUNA_PROXY_MODE', 'auto').strip().lower()
    legacy_relay = os.environ.get('LUNA_PROXY_LOCAL_FORWARD', '').strip().lower() in ('1', 'true', 'yes', 'on')
    legacy_direct = os.environ.get('LUNA_PROXY_LOCAL_FORWARD', '').strip().lower() in ('0', 'false', 'no', 'off')
    if mode == 'relay' or legacy_relay:
        return _start_local_relay(normalized)
    if mode == 'direct' or legacy_direct:
        if ptype == 'socks5':
            emit('info', 'PROXY', 'SOCKS5 with login requires a local relay in Chrome — using relay despite LUNA_PROXY_MODE=direct')
            return _start_local_relay(normalized)
        emit('info', 'PROXY', 'Direct Chrome → Nettify HTTP proxy (CDP auth, no Python relay — fastest)')
        return normalized, None
    if ptype == 'socks5':
        return _start_local_relay(normalized)
    emit('info', 'PROXY', 'Direct Chrome → Nettify HTTP proxy (CDP auth, no Python relay — fastest)')
    return normalized, None

def start_local_proxy_forward(normalized):
    '''Backward compatible — prefer resolve_chrome_proxy().'''

    return resolve_chrome_proxy(normalized)

def stop_local_proxy_forward(forwarder) -> 'None':
    if forwarder:
        try:
            forwarder.stop()
            return
        except Exception:
            pass

async def install_luna_proxy_auth(browser) -> 'None':
    """
    Proxy auth for Chrome: await CDP responses (truedriver's default handlers can race).
    """

    from truedriver import cdp
    auth = getattr(browser, '_proxy_auth', None) or _proxy_auth_from_normalized(getattr(browser.config, 'proxy', None))
    if not auth:
        return
    username = str(auth.get('username') or '')
    password = str(auth.get('password') or '')
    if not username:
        return
    for tab in list(browser.tabs):
        async def on_auth(event: 'cdp.fetch.AuthRequired', _tab=tab) -> 'None':
            try:
                await _tab.send(cdp.fetch.continue_with_auth(request_id=event.request_id, auth_challenge_response=cdp.fetch.AuthChallengeResponse(response='ProvideCredentials', username=username, password=password)))
            except Exception:
                return

        async def on_paused(event: 'cdp.fetch.RequestPaused', _tab=tab) -> 'None':
            if event.response_status_code is not None or event.response_error_reason is not None:
                return
            try:
                await _tab.send(cdp.fetch.continue_request(request_id=event.request_id))
            except Exception:
                return

        tab.add_handler(cdp.fetch.AuthRequired, on_auth)
        tab.add_handler(cdp.fetch.RequestPaused, on_paused)
        try:
            await tab.send(cdp.fetch.enable(handle_auth_requests=True))
        except Exception:
            continue

async def ensure_luna_proxy_auth(browser) -> 'None':
    '''Install awaited CDP proxy auth on every open tab (fixes truedriver auth races).'''

    auth = getattr(browser, '_proxy_auth', None) or _proxy_auth_from_normalized(getattr(browser.config, 'proxy', None))
    if auth and not getattr(browser, '_proxy_auth', None):
        browser._proxy_auth = auth
    await install_luna_proxy_auth(browser)

async def _wait_for_discord_page(page, *, total_timeout=120.0):
    '''Poll until register form exists or we hit chrome-error / timeout.'''

    from discord_register import evaluate_js, _sleep
    import time
    deadline = time.monotonic() + total_timeout
    last_href = ''
    while time.monotonic() < deadline:
        href = str(await evaluate_js(page, "location.href || ''") or '')
        last_href = href
        href_l = href.lower()
        if 'chrome-error' in href_l or href_l.startswith('chrome://'):
            return False, href
        if 'discord.com' in href_l:
            has_email = await evaluate_js(page, '!!document.querySelector(\'input[name="email"]\')')
            if has_email:
                title = await evaluate_js(page, "document.title || ''")
                emit('info', 'DISCORD', f'Register form ready — title: {str(title)[:80]}')
                return True, href
        await _sleep(0.75)
    return False, last_href or 'timeout waiting for Discord register form'

async def probe_browser_proxy(browser) -> 'bool':
    from discord_register import evaluate_js, _sleep
    await ensure_luna_proxy_auth(browser)
    try:
        page = await browser.get('https://api.ipify.org?format=json', timeout=60)
        await _sleep(2.0)
        body = await evaluate_js(page, "document.body ? document.body.innerText : ''")
        text = str(body or '').strip()
        if text:
            emit('info', 'PROXY', f'Browser proxy egress: {text[:120]}')
            return True
        emit('warning', 'PROXY', 'Browser proxy probe returned empty body')
    except Exception as exc:
        emit('warning', 'PROXY', f'Browser proxy probe failed: {exc}')
    return False

async def open_discord_register(browser, *, attempts=3, nav_timeout=120):
    '''Navigate to Discord register; residential proxies need long timeouts and retries.'''

    from discord_register import _sleep
    last_error = None
    for attempt in range(1, attempts + 1):
        emit('info', 'DISCORD', f'Loading discord.com/register (attempt {attempt}/{attempts}, timeout {nav_timeout}s)')
        try:
            await ensure_luna_proxy_auth(browser)
            page = await browser.get('https://discord.com/register', timeout=nav_timeout, new_tab=attempt > 1)
            ok, href = await _wait_for_discord_page(page, total_timeout=float(nav_timeout))
            if ok:
                return page
        except Exception as exc:
            last_error = exc
            emit('warning', 'DISCORD', f'Discord load attempt {attempt} failed: {exc}')
        try:
            last_error = RuntimeError(f'Page did not load (href={href})')
            emit('warning', 'DISCORD', f'Discord not ready after navigation: {href}')
        except Exception as exc:
            last_error = exc
            emit('warning', 'DISCORD', f'Discord load attempt {attempt} failed: {exc}')
        await _sleep(4.0)
    raise RuntimeError(f'Could not open Discord register through the proxy ({last_error}). Your proxy works in curl — if this persists, restart LUNA (npm run dev) so automation updates apply.') from last_error

