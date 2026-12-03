import json
import os
import pathlib
import shutil
import threading
import urllib.error
import urllib.request
import zipfile
from ssl_bundle import install_urllib_ssl_bundle, secure_urlopen
install_urllib_ssl_bundle()
_DOWNLOAD_LOCK = threading.Lock()
STORE_EXTENSION_ID = 'kahepbmokpbbkfognbmimpmnlfibcolf'
RELEASE_API = 'https://api.github.com/repos/nonecap/nonecap-extension/releases/latest'
PROVISION_BASE = 'https://nonecap.com/ext/provision'

def _emit(level, source, message):
    print(json.dumps({'type': 'log', 'level': level, 'source': source, 'message': message}), flush=True)

def extension_cache_dir():
    runtime = os.environ.get('LUNA_RUNTIME_DIR', '').strip()
    if runtime:
        return pathlib.Path(runtime) / 'extensions' / 'nonecap'
    return pathlib.Path(__file__).resolve().parent / '.cache' / 'nonecap'

def _user_data_roots():
    from browser_extension_paths import chromium_user_data_roots
    return chromium_user_data_roots()

def find_installed_store_extension():
    for root in _user_data_roots():
        if root.is_dir():
            for profile_dir in root.iterdir():
                if profile_dir.is_dir():
                    ext_root = profile_dir / 'Extensions' / STORE_EXTENSION_ID
                    if ext_root.is_dir():
                        versions = sorted([path for path in ext_root.iterdir() if path.is_dir() if (path / 'manifest.json').is_file()], key=(lambda path: path.name))
                        if versions:
                            return versions[-1]

def _download_file(url, destination):
    request = urllib.request.Request(url, headers={'User-Agent': 'LUNA-Token-Gen/1.0'})
    with secure_urlopen(request, timeout=120) as response:
        data = response.read()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)

def _latest_release_zip_url():
    request = urllib.request.Request(RELEASE_API, headers={'User-Agent': 'LUNA-Token-Gen/1.0', 'Accept': 'application/vnd.github+json'})
    with secure_urlopen(request, timeout=60) as response:
        payload = json.loads(response.read().decode('utf-8'))
    for asset in payload.get('assets') or []:
        name = str(asset.get('name') or '')
        if name.endswith('.zip'):
            return str(asset['browser_download_url']), name
    raise RuntimeError('NoneCap extension release has no zip asset on GitHub.')

def _extract_zip(zip_path, destination):
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, 'r') as archive:
        archive.extractall(destination)

def _find_unpacked_root(base_dir):
    manifest = base_dir / 'manifest.json'
    if manifest.is_file():
        return base_dir
    for child in base_dir.iterdir():
        if not child.is_dir():
            continue
        if not (child / 'manifest.json').is_file():
            continue
        return child
    raise RuntimeError('Downloaded NoneCap extension is missing manifest.json')

def write_provision_file(extension_dir, api_key):
    api_key = str(api_key or '').strip()
    if not api_key:
        return
    provision_path = pathlib.Path(extension_dir) / 'provision.json'
    provision_path.write_text(json.dumps({'key': api_key}, indent=2), encoding='utf-8')

def _download_and_unpack_bundled(cache_dir, *, log_label='Downloading NoneCap extension from GitHub'):
    zip_url, zip_name = _latest_release_zip_url()
    zip_path = cache_dir.parent / zip_name
    _emit('info', 'CAPTCHA', log_label)
    cache_dir.parent.mkdir(parents=True, exist_ok=True)
    _download_file(zip_url, zip_path)
    if cache_dir.exists():
        shutil.rmtree(cache_dir)
    _extract_zip(zip_path, cache_dir)
    return _find_unpacked_root(cache_dir)

def ensure_bundled_extension(api_key=''):
    with _DOWNLOAD_LOCK:
        cache_dir = extension_cache_dir()
        root = None
        if cache_dir.exists():
            try:
                root = _find_unpacked_root(cache_dir)
            except RuntimeError:
                root = None
        if root is None or not (root / 'manifest.json').is_file():
            root = _download_and_unpack_bundled(cache_dir)
        write_provision_file(root, api_key)
        return root.resolve()

def refresh_bundled_extension(api_key=''):
    '''Re-download the latest NoneCap extension (Repair setup / LUNADriver).'''

    api_key = str(api_key or os.environ.get('LUNA_NONECAP_API_KEY') or '').strip()
    with _DOWNLOAD_LOCK:
        cache_dir = extension_cache_dir()
        root = _download_and_unpack_bundled(cache_dir, log_label='Updating NoneCap extension to latest GitHub release')
        write_provision_file(root, api_key)
        version = ''
        try:
            manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
            version = str(manifest.get('version') or '').strip()
        except (OSError, json.JSONDecodeError, TypeError):
            version = ''
        if version:
            _emit('success', 'CAPTCHA', f'NoneCap extension updated (v{version})')
        else:
            _emit('success', 'CAPTCHA', 'NoneCap extension updated')
        return root.resolve()

def extension_browser_args(extension_path):
    path = str(pathlib.Path(extension_path).resolve())
    return ['--disable-features=DisableDisableExtensionsExceptCommandLineSwitch,DisableLoadExtensionCommandLineSwitch', f'--load-extension={path}', f'--disable-extensions-except={path}']

def prepare_nonecap_for_browser(api_key='', *, bundled_only=None):
    api_key = str(api_key or os.environ.get('LUNA_NONECAP_API_KEY') or '').strip()
    if bundled_only is None:
        bundled_only = os.environ.get('LUNA_NONECAP_BUNDLED_ONLY', '1').strip().lower() not in ('0', 'false', 'no', 'off')
    if not bundled_only:
        installed = find_installed_store_extension()
        if installed:
            _emit('info', 'CAPTCHA', 'Using installed NoneCap extension from your browser profile')
            setup_url = f'{PROVISION_BASE}#{api_key}' if api_key else ''
            return installed.resolve(), setup_url
    extension_dir = ensure_bundled_extension(api_key)
    _emit('info', 'CAPTCHA', 'Loaded bundled NoneCap extension for this session')
    if api_key:
        _emit('info', 'CAPTCHA', 'NoneCap key written to provision.json — skipping nonecap.com URL (saves proxy hop)')
        return extension_dir, ''
    return extension_dir, ''

def build_captcha_browser_args(enabled, api_key=''):
    if not enabled:
        return [], ''
    extension_path, setup_url = prepare_nonecap_for_browser(api_key=api_key)
    return extension_browser_args(extension_path), setup_url

def provision_setup_url(api_key=''):
    api_key = str(api_key or os.environ.get('LUNA_NONECAP_API_KEY') or '').strip()
    if not api_key:
        return ''
    return f'{PROVISION_BASE}#{api_key}'

_PROVISION_OK_SCRIPT = '\n(() => {\n  const el = document.querySelector(\'#nonecap-provision-result[data-ok="true"]\');\n  if (el) return true;\n  return (document.title || \'\').includes(\'NoneCap provisioned\');\n})()\n'

async def apply_nonecap_provision(browser, api_key=''):
    from discord_register import _sleep, evaluate_js
    url = provision_setup_url(api_key)
    if not url:
        return True
    _emit('info', 'CAPTCHA', 'Provisioning NoneCap API key in the extension')
    page = await browser.get(url, timeout=90)
    deadline = __import__('time').monotonic() + 45
    while __import__('time').monotonic() < deadline:
        if await evaluate_js(page, _PROVISION_OK_SCRIPT):
            _emit('success', 'CAPTCHA', 'NoneCap extension provisioned')
            await _sleep(1.0)
            return True
        await _sleep(0.4)
    _emit('warning', 'CAPTCHA', 'NoneCap provision page did not confirm — check your API key (nc_live_…)')
    return False

