from urllib.parse import unquote, urlparse
import os
import re
import secrets
import string

def proxy_url_from_normalized(normalized, *, default_scheme: str='http') -> str:
    '''Build proxy URL for curl_cffi / NoneCap (http or socks5).'''

    from urllib.parse import quote
    if not isinstance(normalized, dict):
        return ''
    user = str(normalized.get('username') or '')
    pwd = str(normalized.get('password') or '')
    server = str(normalized.get('server') or '')
    if '://' in server:
        _, server = server.split('://', 1)
    if not server:
        return ''
    ptype = str(normalized.get('type') or default_scheme).lower()
    scheme = 'socks5' if ptype in ('socks5', 'socks') else 'http'
    if user:
        return f'{scheme}://{quote(user, safe='')}:{quote(pwd, safe='')}@{server}'
    return f'{scheme}://{server}'

def parse_proxy_lines(text):
    lines = []
    for line in str(text or '').splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        lines.append(stripped)
    return lines

def proxy_for_task_index(proxy_lines, task_index_zero_based):
    if not proxy_lines:
        return
    line = proxy_lines[int(task_index_zero_based) % len(proxy_lines)]
    return normalize_proxy(line)

def _strip_wrapping_quotes(raw):
    text = str(raw or '').strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1].strip()
    return text

def _proxy_type_from_scheme(scheme):
    value = (scheme or 'http').lower()
    if value in ('socks5', 'socks'):
        return 'socks5'
    if value in ('socks4',):
        return 'socks4'
    return 'http'

def _proxy_type_from_server(server):
    text = str(server or '').lower()
    port = ''
    if ':' in text:
        port = text.rsplit(':', 1)[-1]
    if port == '1080' or 'socks5' in text or 'socks://' in text:
        return 'socks5'
    return 'http'

def _auth_dict(server, username, password, *, scheme=None):
    server = str(server or '').strip()
    if '://' in server:
        _, server = server.split('://', 1)
    username = unquote(str(username or ''))
    password = unquote(str(password or ''))
    if not server:
        return
    proxy_type = _proxy_type_from_scheme(scheme) if scheme else _proxy_type_from_server(server)
    return {'server': server, 'username': username, 'password': password, 'type': proxy_type}

def normalize_proxy(line):
    '''Return a truedriver-compatible proxy string or dict.'''

    raw = _strip_wrapping_quotes(line)
    if not raw:
        return
    if '://' in raw:
        parsed = urlparse(raw)
        if not parsed.hostname:
            return raw
        host = parsed.hostname
        port = parsed.port
        server = f'{host}:{port}' if port else host
        scheme = parsed.scheme
        if parsed.username or parsed.password is not None:
            return _auth_dict(server, parsed.username or '', parsed.password or '', scheme=scheme)
        return {'server': server, 'type': _proxy_type_from_scheme(scheme)}
    if '@' in raw:
        creds, server = raw.rsplit('@', 1)
        if ':' in creds:
            username, password = creds.split(':', 1)
            return _auth_dict(server, username, password)
    if raw.count(':') >= 3:
        host, port, username, password = raw.rsplit(':', 3)
        if port.isdigit() and host:
            return _auth_dict(f'{host}:{port}', username, password)
    if raw.count(':') == 1:
        host, port = raw.split(':', 1)
        if port.isdigit() and host:
            return {'server': raw, 'type': 'http'}
    return raw

def proxy_log_label(proxy):
    if not proxy:
        return 'direct connection'
    if isinstance(proxy, dict):
        ptype = (proxy.get('type') or 'http').upper()
        return f'{ptype} proxy {proxy.get('server', '?')}'
    text = str(proxy)
    if '@' in text:
        return f'HTTP proxy …@{text.rsplit('@', 1)[-1]}'
    return f'HTTP proxy {text}'

def describe_proxy_parse(line):
    '''Human-readable parse result for logs (no password).'''

    parsed = normalize_proxy(line)
    if not parsed:
        return 'invalid (empty)'
    if isinstance(parsed, str):
        return f'unparsed string (check format): {parsed[:80]}'
    user = parsed.get('username') or ''
    user_hint = f' user={user[:24]}…' if len(user) > 24 else f' user={user}' if user else ''
    return f'{parsed.get('type', 'http')} {parsed.get('server')}{user_hint}'

def _random_session_id(length: int=6) -> str:
    '''Nettify sticky ids are often 6 chars (dashboard generator), not always 8.'''

    alphabet = string.ascii_lowercase + string.digits
    return ''.join((secrets.choice(alphabet) for _ in range(length)))

def _nettify_sticky_match(username: str):
    return re.search('-session-([a-z0-9]+)-time-(\\d+)', str(username or ''), re.IGNORECASE)

def _username_has_sticky_session(username: str) -> bool:
    text = str(username or '')
    if _nettify_sticky_match(text):
        return True
    if re.search('-sessid-', text, re.IGNORECASE):
        return True
    if re.search('-ssid-', text, re.IGNORECASE):
        return True
    return False

def _username_has_duplicate_sticky_sessions(username: str) -> bool:
    return len(re.findall('-session-', str(username or ''), re.IGNORECASE)) > 1

def with_sticky_proxy_session(proxy, *, session_id: str | None=None, minutes: int=15):
    '''
    Pin residential gateway usernames to one exit IP for the captcha window.

    NoneCap + Discord enterprise captcha require the same egress for solve and submit;
    rotating `-country-XX` lines without `-session-` often cause invalid-response.
    '''

    if not isinstance(proxy, dict):
        return proxy
    if os.environ.get('LUNA_PROXY_STICKY', '1').strip().lower() in ('0', 'false', 'no', 'off'):
        return proxy
    user = str(proxy.get('username') or '')
    if not user:
        return proxy
    if _username_has_duplicate_sticky_sessions(user):
        return proxy
    if _username_has_sticky_session(user):
        return proxy
    if '-session-' in user.lower():
        return proxy
    sid = str(session_id or _random_session_id(6)).lower()
    sid = re.sub('[^a-z0-9]', '', sid)[:8] or _random_session_id(6)
    hold = max(1, min(int(minutes), 60))
    return {**proxy, 'username': f'{user}-session-{sid}-time-{hold}'}

def sticky_session_log_hint(proxy) -> str:
    if not isinstance(proxy, dict):
        return ''
    user = str(proxy.get('username') or '')
    match = _nettify_sticky_match(user)
    if not match:
        return ''
    return f'sticky session {match.group(1)} ({match.group(2)}m)'

def sticky_session_source_note(proxy_before, proxy_after) -> str:
    """'nettify' if line already had session, 'luna' if we appended, '' if none."""

    if not (isinstance(proxy_before, dict) and isinstance(proxy_after, dict)):
        return ''
    before = str(proxy_before.get('username') or '')
    after = str(proxy_after.get('username') or '')
    if _username_has_duplicate_sticky_sessions(after):
        return 'duplicate'
    if before != after:
        return 'luna'
    if _nettify_sticky_match(before):
        return 'nettify'
    return ''

