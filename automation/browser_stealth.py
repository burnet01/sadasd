'''
Browser anti-detect helpers for truedriver + real Chrome/Brave.

JA3 note: Discord page loads use the real browser TLS stack (Chrome/Brave). That
already presents a genuine Chrome JA3/JA4 on the wire — which is what you want
for in-browser registration. This module aligns HTTP client hints, locale, and
common automation leaks so the session matches that TLS identity. Custom JA3
spoofing would require replacing the browser network stack (not CDP); we do not
do that here.

Set LUNA_STEALTH=0 to disable enhancements for debugging.
Optional: LUNA_STEALTH_TIMEZONE, LUNA_DISCORD_TLS_IMPERSONATE=0 (urllib only for API).
Set LUNA_ENABLE_AUTOMATION=1 only if TrueDriver fails without --enable-automation (harms hCaptcha trust).
UI locale is always en-US for automation (Discord birthday labels, etc.).
'''

from __future__ import annotations
import os
import plistlib
import re
import sys
from dataclasses import dataclass
from typing import Any
from ssl_bundle import get_ssl_context, install_urllib_ssl_bundle
install_urllib_ssl_bundle()

def stealth_enabled():
    return os.environ.get('LUNA_STEALTH', '1').strip().lower() not in ('0', 'false', 'no', 'off')

@dataclass(frozen=True)
class StealthProfile:
    user_agent: 'str'
    accept_language: 'str'
    platform: 'str'
    timezone_id: 'str'
    locale: 'str'
    chrome_major: 'str'
    chrome_full: 'str'

def _browser_path_for_profile(explicit: 'str | None') -> 'str | None':
    if explicit:
        return explicit
    for key in ('LUNA_STEALTH_BROWSER_PATH', 'LUNA_BROWSER_EXECUTABLE', 'LUNA_CHROME_PATH'):
        value = (os.environ.get(key) or '').strip()
        if not value:
            continue
        return value

def _read_last_version_file(exe_path: 'str') -> 'str | None':
    app_dir = os.path.dirname(os.path.abspath(exe_path))
    last_version_path = os.path.join(app_dir, 'Last Version')
    if not os.path.isfile(last_version_path):
        return
    try:
        with open(last_version_path, encoding='utf-8', errors='replace') as handle:
            text = handle.read().strip()
        if re.fullmatch('\\d+\\.\\d+\\.\\d+\\.\\d+', text):
            return text
    except OSError:
        return

def _read_mac_bundle_version(exe_path: 'str') -> 'str | None':
    if sys.platform != 'darwin':
        return
    macos_dir = os.path.dirname(os.path.abspath(exe_path))
    plist_path = os.path.normpath(os.path.join(macos_dir, '..', 'Info.plist'))
    if not os.path.isfile(plist_path):
        return
    try:
        with open(plist_path, 'rb') as handle:
            info = plistlib.load(handle)
        short = str(info.get('CFBundleShortVersionString') or '').strip()
        if not short:
            return
        if re.fullmatch('\\d+\\.\\d+\\.\\d+\\.\\d+', short):
            return short
        parts = short.split('.')
        while len(parts) < 4:
            parts.append('0')
    except (OSError, plistlib.InvalidFileException, TypeError, ValueError):
        return
    return '.'.join(parts[:4])

def _chrome_version_from_registry(exe_path: 'str') -> 'str | None':
    if os.name != 'nt':
        return
    try:
        import winreg
    except ImportError:
        return
    lower = exe_path.lower()
    if 'brave' in lower:
        candidates = [(winreg.HKEY_CURRENT_USER, 'Software\\BraveSoftware\\Brave-Browser\\BLBeacon'), (winreg.HKEY_LOCAL_MACHINE, 'SOFTWARE\\BraveSoftware\\Brave-Browser\\BLBeacon')]
    else:
        candidates = [(winreg.HKEY_CURRENT_USER, 'Software\\Google\\Chrome\\BLBeacon'), (winreg.HKEY_LOCAL_MACHINE, 'SOFTWARE\\Google\\Chrome\\BLBeacon')]
    for hive, subkey in candidates:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                version, _ = winreg.QueryValueEx(key, 'version')
                text = str(version or '').strip()
                if re.fullmatch('\\d+\\.\\d+\\.\\d+\\.\\d+', text):
                    return text
        except OSError:
            continue
        try:
            pass
        except OSError:
            continue

def resolve_chrome_version(browser_executable_path: 'str | None'=None) -> 'tuple[str, str]':
    """Return (major, full) e.g. ('131', '131.0.6778.85') without launching the browser."""

    path = _browser_path_for_profile(browser_executable_path)
    if path:
        for resolver in _read_last_version_file, _read_mac_bundle_version, _chrome_version_from_registry:
            full = resolver(path)
            if full:
                major = full.split('.', 1)[0]
                return major, full
        match = re.search('(\\d+)\\.\\d+\\.\\d+\\.\\d+', path)
        if match:
            major = match.group(1)
            return major, f'{major}.0.0.0'
    return ('131', '131.0.0.0')

def _stealth_platform_meta():
    if sys.platform == 'darwin':
        arch = (os.uname().machine or '').lower()
        is_arm = arch in ('arm64', 'aarch64')
        if is_arm:
            return {'user_agent_tpl': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_full} Safari/537.36', 'navigator_platform': 'MacIntel', 'cdp_platform': 'macOS', 'cdp_platform_version': '14.0.0', 'cdp_architecture': 'arm' if is_arm else 'x86', 'cdp_bitness': '64', 'webgl_vendor': 'Apple Inc.', 'webgl_renderer': 'Apple M1'}
        return {'user_agent_tpl': None, 'navigator_platform': None, 'cdp_platform': None, 'cdp_platform_version': None, 'cdp_architecture': None, 'cdp_bitness': None, 'webgl_vendor': None, 'webgl_renderer': 'Intel Iris OpenGL Engine'}
    return {'user_agent_tpl': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_full} Safari/537.36', 'navigator_platform': 'Win32', 'cdp_platform': 'Windows', 'cdp_platform_version': '15.0.0', 'cdp_architecture': 'x86', 'cdp_bitness': '64', 'webgl_vendor': 'Intel Inc.', 'webgl_renderer': 'Intel(R) UHD Graphics'}

def build_stealth_profile(browser_executable_path: 'str | None'=None) -> 'StealthProfile':
    major, chrome_full = resolve_chrome_version(browser_executable_path)
    meta = _stealth_platform_meta()
    user_agent = meta['user_agent_tpl'].format(chrome_full=chrome_full)
    timezone_id = (os.environ.get('LUNA_STEALTH_TIMEZONE') or 'America/New_York').strip() or 'America/New_York'
    locale = 'en-US'
    accept_language = 'en-US,en;q=0.9'
    return StealthProfile(user_agent=user_agent, accept_language=accept_language, platform=meta['navigator_platform'], timezone_id=timezone_id, locale=locale, chrome_major=major, chrome_full=chrome_full)

def external_api_headers(*, accept: 'str'='application/json') -> 'dict[str, str]':
    '''Browser-like headers for third-party APIs (Cloudflare-friendly).'''

    profile = build_stealth_profile()
    return {'User-Agent': profile.user_agent, 'Accept': accept, 'Accept-Language': profile.accept_language}

def _curl_impersonate_target(chrome_major: 'str') -> 'str':
    try:
        major = int(chrome_major)
    except ValueError:
        major = 131
    if major >= 131:
        return 'chrome131'
    if major >= 124:
        return 'chrome124'
    if major >= 120:
        return 'chrome120'
    return 'chrome120'

def tls_impersonation_enabled() -> 'bool':
    return os.environ.get('LUNA_DISCORD_TLS_IMPERSONATE', '1').strip().lower() not in ('0', 'false', 'no', 'off')

def discord_api_request(method: 'str', url: 'str', *, data: 'bytes | None'=None, headers: 'dict[str, str] | None'=None, timeout: 'float'=45) -> 'bytes':
    '''
    HTTP request to Discord with Chrome-like TLS (curl_cffi) when installed.
    Falls back to urllib otherwise.
    '''

    header_map = dict(headers or {})
    if tls_impersonation_enabled():
        try:
            from curl_cffi import requests as curl_requests
            profile = build_stealth_profile()
            impersonate = _curl_impersonate_target(profile.chrome_major)
            response = curl_requests.request(method.upper(), url, data=data, headers=header_map, timeout=timeout, impersonate=impersonate)
            body = response.content or b''
            if response.status_code >= 400:
                detail = body.decode('utf-8', errors='replace').strip()
                message = detail or response.reason or f'HTTP {response.status_code}'
                raise RuntimeError(f'Discord API error ({response.status_code}): {message}')
            return body
        except ImportError:
            pass
    import urllib.error
    import urllib.request
    profile = build_stealth_profile()
    merged = {'User-Agent': profile.user_agent, 'Accept-Language': profile.accept_language, **header_map}
    request = urllib.request.Request(url, data=data, method=method.upper(), headers=merged)
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=get_ssl_context()) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode('utf-8', errors='replace').strip()
        message = detail or error.reason or f'HTTP {error.code}'
        raise RuntimeError(f'Discord API error ({error.code}): {message}') from error
    except urllib.error.URLError as error:
        reason = str(error.reason)
        if 'CERTIFICATE_VERIFY_FAILED' in reason or 'certificate verify failed' in reason.lower():
            from ssl_bundle import ssl_verify_failed_message
            raise RuntimeError(ssl_verify_failed_message('Discord')) from error
        raise RuntimeError(f'Discord API error: {error.reason}') from error

def merge_stealth_browser_args(existing: 'list[str] | None') -> 'list[str]':
    '''Reserved — do not inject Chrome CLI flags (breaks truedriver temp profiles on some setups).'''

    return list(existing or [])

def append_english_chrome_args(browser_args: 'list[str] | None') -> 'list[str]':
    '''Force Chrome/Brave UI + Accept-Language to English (Discord automation expects en-US).'''

    args = list(browser_args or [])
    for key, value in (('lang', 'en-US'), ('accept-lang', 'en-US,en')):
        prefix = f'--{key}='
        args = [item for item in args if not item.startswith(prefix)]
        args.append(f'{prefix}{value}')
    return args

def chrome_hardware_acceleration_disabled():
    '''
    Default: hardware GPU ON (more normal WebGL for Discord / hCaptcha).
    Set LUNA_CHROME_SOFTWARE_GL=1 to force SwiftShader (old behavior; use if Chrome hangs).
    LUNA_CHROME_GPU=0 also forces software GL; LUNA_CHROME_GPU=1 forces hardware on.
    '''

    raw = os.environ.get('LUNA_CHROME_GPU', '').strip().lower()
    if raw in ('0', 'false', 'no', 'off'):
        return True
    if raw in ('1', 'true', 'yes', 'on'):
        return False
    software = os.environ.get('LUNA_CHROME_SOFTWARE_GL', '').strip().lower()
    return software in ('1', 'true', 'yes', 'on')

def append_disable_hardware_acceleration_args(browser_args: 'list[str] | None') -> 'list[str]':
    """Force software rendering — reduces Discord/Chrome 'Not responding' on automation profiles."""

    if not chrome_hardware_acceleration_disabled():
        return list(browser_args or [])
    args = list(browser_args or [])
    for flag in ('--disable-gpu', '--disable-gpu-compositing', '--disable-accelerated-2d-canvas', '--disable-accelerated-jpeg-decoding', '--disable-accelerated-mjpeg-decode', '--disable-accelerated-video-decode', '--disable-accelerated-video-encode', '--use-angle=swiftshader', '--use-gl=angle', '--disable-features=Vulkan'):
        _append_browser_arg(args, flag)
    return args

def append_automation_chrome_args(browser_args: 'list[str] | None') -> 'list[str]':
    '''
    Reduce Chrome hangs during automation (save-password modal, sync prompts).
    Safe for ephemeral temp profiles used by Token Gen.
    '''

    args = list(browser_args or [])
    for flag in ('--disable-features=PasswordManager,AutofillServerCommunication,PasswordImport,PasswordManagerOnboarding,AutofillServerCommunication,PasswordLeakDetection,PasswordSuggestion,GooglePasswordManager', '--password-store=basic', '--disable-sync', '--disable-renderer-backgrounding', '--disable-backgrounding-occluded-windows'):
        _append_browser_arg(args, flag)
    if os.name == 'nt':
        _append_browser_arg(args, '--disable-features=TranslateUI')
    args = append_disable_hardware_acceleration_args(args)
    return args

def apply_english_launch_defaults(start_kwargs: 'dict[str, Any]') -> 'None':
    '''Always set English before td.start — independent of LUNA_STEALTH.'''

    args = finalize_browser_launch_args(start_kwargs.get('browser_args'))
    start_kwargs['browser_args'] = args or None

def _append_browser_arg(args: 'list[str]', flag: 'str') -> 'None':
    prefix = flag.split('=', 1)[0]
    if any((item == flag or item.startswith(f'{prefix}=') for item in args)):
        return
    args.append(flag)

def sanitize_browser_launch_args(browser_args: 'list[str] | None') -> 'list[str]':
    '''Drop flags that make Discord unstable (truedriver expert mode / copied Chrome shortcuts).'''

    blocked_prefixes = ('--disable-web-security', '--disable-site-isolation-trials')
    cleaned = []
    for item in list(browser_args or []):
        text = str(item or '').strip()
        if text:
            if any((text == prefix or text.startswith(f'{prefix}=') for prefix in blocked_prefixes)):
                continue
            cleaned.append(text)
    return cleaned

def legacy_automation_flag_enabled() -> 'bool':
    return os.environ.get('LUNA_ENABLE_AUTOMATION', '').strip().lower() in ('1', 'true', 'yes', 'on')

def finalize_browser_launch_args(browser_args: 'list[str] | None') -> 'list[str]':
    args = sanitize_browser_launch_args(browser_args)
    args = append_english_chrome_args(args)
    args = append_automation_chrome_args(args)
    if legacy_automation_flag_enabled():
        _append_browser_arg(args, '--enable-automation')
        return args
    if stealth_enabled():
        _append_browser_arg(args, '--disable-blink-features=AutomationControlled')
    return args

def apply_platform_truedriver_defaults(start_kwargs: 'dict[str, Any]') -> 'None':
    '''truedriver uses sandbox=False (not no_sandbox) and short default CDP connect windows.'''

    start_kwargs.pop('no_sandbox', None)
    start_kwargs.setdefault('expert', False)
    start_kwargs.setdefault('browser_connection_timeout', 1.0)
    start_kwargs.setdefault('browser_connection_max_tries', 45)
    if sys.platform == 'darwin':
        start_kwargs['sandbox'] = False
        args = list(start_kwargs.get('browser_args') or [])
        for flag in ('--disable-dev-shm-usage', '--disable-breakpad'):
            _append_browser_arg(args, flag)
        start_kwargs['browser_args'] = args or None

async def start_truedriver_browser(start_kwargs: 'dict[str, Any]', emit=None, log_source: 'str'='LUNADRIVER'):
    '''Start Chrome/Brave with short retries when the debugging port is not ready yet.'''

    import asyncio
    import truedriver as td
    last_error = None
    attempts = 5 if sys.platform == 'darwin' else 3
    for attempt in range(1, attempts + 1):
        try:
            browser = await td.start(**start_kwargs)
            if emit:
                if chrome_hardware_acceleration_disabled():
                    emit('info', log_source, 'Chrome using software GL (set LUNA_CHROME_SOFTWARE_GL=0 to use hardware GPU for better captcha trust)')
                else:
                    emit('info', log_source, 'Chrome hardware acceleration enabled (better WebGL fingerprint for Discord)')
        except Exception as exc:
            last_error = exc
            message = str(exc)
            retryable = 'Failed to connect to browser' in message or 'Connection refused' in message
            if retryable and attempt < attempts:
                wait_s = min(8, attempt * 2)
                if emit:
                    emit('warning', log_source, f'Browser launch attempt {attempt}/{attempts} failed — retrying in {wait_s}s…')
                await asyncio.sleep(wait_s)
            continue
        return browser
    if last_error:
        raise last_error
    raise RuntimeError('Browser launch failed.')

async def prime_browser_locale(browser, stealth_profile: 'StealthProfile | None') -> 'None':
    '''Apply CDP locale/headers on the first tab before any navigation.'''

    if not stealth_profile or not browser:
        return
    tabs = list(getattr(browser, 'tabs', []) or [])
    if not tabs:
        return
    await apply_page_stealth(tabs[0], stealth_profile)

def enrich_truedriver_start_kwargs(start_kwargs: 'dict[str, Any]', browser_executable_path: 'str | None') -> 'StealthProfile | None':
    apply_platform_truedriver_defaults(start_kwargs)
    apply_english_launch_defaults(start_kwargs)
    if not stealth_enabled():
        return
    if browser_executable_path:
        os.environ['LUNA_STEALTH_BROWSER_PATH'] = browser_executable_path
    profile = build_stealth_profile(browser_executable_path)
    return profile

def _stealth_init_script(profile: 'StealthProfile') -> 'str':
    meta = _stealth_platform_meta()
    platform = profile.platform or meta['navigator_platform']
    webgl_vendor = meta['webgl_vendor']
    webgl_renderer = meta['webgl_renderer']
    return f"\n(() => {{\n  const patch = (object, key, value) => {{\n    try {{\n      Object.defineProperty(object, key, {{ get: () => value, configurable: true }});\n    }} catch (e) {{}}\n  }};\n\n  patch(navigator, 'webdriver', undefined);\n  patch(navigator, 'languages', ['en-US', 'en']);\n  patch(navigator, 'language', 'en-US');\n  patch(navigator, 'platform', '{platform}');\n  patch(navigator, 'hardwareConcurrency', 8);\n  patch(navigator, 'deviceMemory', 8);\n  patch(navigator, 'maxTouchPoints', 0);\n\n  if (!window.chrome) {{\n    window.chrome = {{ runtime: {{}} }};\n  }} else if (!window.chrome.runtime) {{\n    window.chrome.runtime = {{}};\n  }}\n\n  const originalQuery = window.navigator.permissions && window.navigator.permissions.query;\n  if (originalQuery) {{\n    window.navigator.permissions.query = (parameters) => (\n      parameters && parameters.name === 'notifications'\n        ? Promise.resolve({{ state: Notification.permission, onchange: null }})\n        : originalQuery(parameters)\n    );\n  }}\n\n  const getParameter = WebGLRenderingContext.prototype.getParameter;\n  WebGLRenderingContext.prototype.getParameter = function(parameter) {{\n    if (parameter === 37445) return '{webgl_vendor}';\n    if (parameter === 37446) return '{webgl_renderer}';\n    return getParameter.apply(this, arguments);\n  }};\n\n  if (typeof WebGL2RenderingContext !== 'undefined') {{\n    const getParameter2 = WebGL2RenderingContext.prototype.getParameter;\n    WebGL2RenderingContext.prototype.getParameter = function(parameter) {{\n      if (parameter === 37445) return '{webgl_vendor}';\n      if (parameter === 37446) return '{webgl_renderer}';\n      return getParameter2.apply(this, arguments);\n    }};\n  }}\n}})();\n"

async def reduce_chrome_ui_noise(page) -> 'None':
    '''Reduce save-password / autofill overlays that can wedge Discord on Windows.'''

    if not page:
        return
    from truedriver import cdp
    try:
        await page.send(cdp.autofill.disable())
    except Exception:
        pass
    try:
        from truedriver.core.keys import SpecialKeys
        for _ in range(3):
            await page.send_keys(SpecialKeys.ESCAPE)
            await __import__('asyncio').sleep(0.35)
    except Exception:
        return

async def apply_page_stealth(page, profile: 'StealthProfile | None') -> 'None':
    if not stealth_enabled() or not profile:
        await reduce_chrome_ui_noise(page)
        return
    from truedriver import cdp
    brands = [cdp.emulation.UserAgentBrandVersion(brand='Chromium', version=profile.chrome_major), cdp.emulation.UserAgentBrandVersion(brand='Google Chrome', version=profile.chrome_major), cdp.emulation.UserAgentBrandVersion(brand='Not_A Brand', version='24')]
    meta = _stealth_platform_meta()
    metadata = cdp.emulation.UserAgentMetadata(platform=meta['cdp_platform'], platform_version=meta['cdp_platform_version'], architecture=meta['cdp_architecture'], model='', mobile=False, brands=brands, full_version_list=brands, full_version=profile.chrome_full, bitness=meta['cdp_bitness'], wow64=False)
    await page.send(cdp.network.set_user_agent_override(user_agent=profile.user_agent, accept_language=profile.accept_language, platform=profile.platform, user_agent_metadata=metadata))
    await page.send(cdp.emulation.set_timezone_override(timezone_id=profile.timezone_id))
    await page.send(cdp.emulation.set_locale_override(locale=profile.locale))
    await page.send(cdp.emulation.set_geolocation_override(latitude=40.7128, longitude=-74.006, accuracy=50))
    await page.send(cdp.page.add_script_to_evaluate_on_new_document(_stealth_init_script(profile)))
    await reduce_chrome_ui_noise(page)

def stealth_log_line():
    if not stealth_enabled():
        return 'Stealth enhancements disabled (LUNA_STEALTH=0).'
    profile = build_stealth_profile()
    try:
        import curl_cffi
        if tls_impersonation_enabled():
            tls_ok = 'Discord API uses Chrome TLS impersonation (curl_cffi).'
        else:
            tls_ok = 'Discord API TLS impersonation disabled (LUNA_DISCORD_TLS_IMPERSONATE=0).'
    except ImportError:
        tls_ok = 'pip install curl_cffi for Chrome JA3 on Discord API calls; in-browser registration already uses real Chrome TLS.'
    automation_note = 'Chrome --enable-automation (legacy LUNA_ENABLE_AUTOMATION=1).' if legacy_automation_flag_enabled() else 'AutomationControlled blink feature disabled.'
    return f'Stealth active — Chrome/{profile.chrome_full}, Client Hints + locale aligned. {automation_note} In-browser JA3 = real browser. {tls_ok}'

# WARNING: Decompyle incomplete
