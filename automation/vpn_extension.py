'''Browser VPN extensions (installed from Chrome Web Store in Chrome/Brave).'''

from __future__ import annotations
import json
import pathlib
STORE_1VPN_ID = 'akcocjjpkmlniicdeemdceeajlmoabhg'
VPN_CATALOG = {'1VPN': {'id': STORE_1VPN_ID, 'label': '1VPN ΓÇô Free VPN Proxy', 'store_url': 'https://chromewebstore.google.com/detail/free-vpn-proxy-1vpn/akcocjjpkmlniicdeemdceeajlmoabhg'}}

def _emit(level, source, message):
    print(json.dumps({'type': 'log', 'level': level, 'source': source, 'message': message}), flush=True)

def extension_id_for_provider(provider: 'str') -> 'str':
    key = str(provider or '1VPN').strip() or '1VPN'
    meta = VPN_CATALOG.get(key)
    if not meta:
        raise RuntimeError(f"Unknown VPN provider '{key}'. Supported: {', '.join(VPN_CATALOG)}")
    return str(meta['id'])

def find_installed_extension(extension_id: 'str', browser_executable: 'str | None'=None) -> 'pathlib.Path | None':
    from browser_extension_paths import chromium_user_data_roots
    preferred = []
    if browser_executable:
        lower = str(browser_executable).lower().replace('\\', '/')
        if 'brave' in lower:
            preferred = [root for root in chromium_user_data_roots() if 'brave' in str(root).lower()]
        elif 'chrome' in lower or 'chromium' in lower:
            preferred = [root for root in chromium_user_data_roots() if 'chrome' in str(root).lower()]
    roots = preferred + [root for root in chromium_user_data_roots() if root not in preferred]
    for root in roots:
        if root.is_dir():
            for profile_dir in root.iterdir():
                if not profile_dir.is_dir():
                    continue
                if profile_dir.name in ('System Profile', 'Guest Profile', 'Crashpad'):
                    continue
                ext_root = profile_dir / 'Extensions' / extension_id
                if ext_root.is_dir():
                    versions = sorted([path for path in ext_root.iterdir()
                         if path.is_dir()
                         if (path / 'manifest.json').is_file()], key=(lambda path: path.name))
                    if versions:
                        return versions[-1]

def resolve_vpn_extension_path(provider: 'str', browser_executable: 'str | None'=None) -> 'pathlib.Path':
    key = str(provider or '1VPN').strip() or '1VPN'
    meta = VPN_CATALOG.get(key)
    if not meta:
        raise RuntimeError(f"Unknown VPN provider '{key}'.")
    found = find_installed_extension(meta['id'], browser_executable)
    if not found:
        raise RuntimeError(f'Install {meta['label']} in the same browser you selected for LUNA (Chrome or Brave), then retry. Store: {meta['store_url']}')
    return found.resolve()

def build_vpn_browser_path(provider: 'str', browser_executable: 'str | None'=None) -> 'pathlib.Path':
    path = resolve_vpn_extension_path(provider, browser_executable)
    _emit('info', 'VPN', f'Loading {provider} from your browser profile ({path.name})')
    return path

_ACTIVATE_VPN_CLICK_JS = '\n(() => {\n  const want = [\'connect\', \'quick connect\', \'start\', \'enable vpn\', \'turn on\', \'vpn on\', \'click to connect\'];\n  const click = (el) => {\n    try {\n      el.click();\n      return true;\n    } catch (e) {}\n    return false;\n  };\n  const nodes = [\n    ...document.querySelectorAll(\'button, a, [role="button"], input[type="button"], input[type="submit"]\'),\n    ...document.querySelectorAll(\'[class*="connect"], [class*="toggle"], [class*="switch"]\'),\n  ];\n  for (const el of nodes) {\n    const text = (el.innerText || el.value || el.getAttribute(\'aria-label\') || \'\').trim().toLowerCase();\n    if (!text) continue;\n    if (want.some((label) => text.includes(label))) {\n      if (click(el)) return true;\n    }\n  }\n  const big = document.querySelector(\'button[class*="primary"], .btn-primary, [data-testid*="connect"]\');\n  if (big && click(big)) return true;\n  return false;\n})()\n'

async def activate_vpn(browser, provider: 'str'='1VPN'):
    from discord_register import _sleep, evaluate_js
    extension_id = extension_id_for_provider(provider)
    suffixes = ('popup.html', 'index.html', 'src/popup/popup.html', 'popup/index.html')
    for suffix in suffixes:
        url = f'chrome-extension://{extension_id}/{suffix}'
        try:
            _emit('info', 'VPN', 'Activating 1VPN…')
            page = await browser.get(url, timeout=60, new_tab=True)
            await _sleep(2.0)
            clicked = await evaluate_js(page, _ACTIVATE_VPN_CLICK_JS)
            if clicked:
                _emit('success', 'VPN', f'{provider} connect clicked — waiting for tunnel')
                await _sleep(3.0)
                return True
        except Exception as error:
            _emit('warning', 'VPN', f'1VPN UI ({suffix}): {error}')
            continue
    _emit('warning', 'VPN', f'Could not auto-activate {provider}. Use the extension icon in the browser toolbar and tap Connect.')
    return False

