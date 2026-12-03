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

def _emit(level, source, message):
    print(json.dumps({'type': 'log', 'level': level, 'source': source, 'message': message}), flush=True)

STORE_EXTENSION_ID = 'dknlfmjaanfblgfdfebhijalfmhmjjjo'
AUTOMATION_ZIP_URL = 'https://github.com/NopeCHALLC/nopecha-extension/releases/latest/download/chromium_automation.zip'

def extension_cache_dir():
    runtime = os.environ.get('LUNA_RUNTIME_DIR', '').strip()
    if runtime:
        return pathlib.Path(runtime) / 'extensions' / 'nopecha-automation'
    return pathlib.Path(__file__).resolve().parent / '.cache' / 'nopecha-automation'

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
    raise RuntimeError('Downloaded NopeCHA extension is missing manifest.json')

def patch_manifest_settings(extension_dir, api_key):
    manifest_path = pathlib.Path(extension_dir) / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    nopecha = manifest.setdefault('nopecha', {})
    if api_key:
        nopecha['key'] = api_key
    nopecha['enabled'] = True
    for prefix in ('hcaptcha', 'recaptcha', 'funcaptcha', 'turnstile'):
        nopecha[f'{prefix}_auto_open'] = True
        nopecha[f'{prefix}_auto_solve'] = True
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding='utf-8')

def _download_and_unpack_automation(cache_dir, *, log_label='Downloading NopeCHA automation extension'):
    zip_path = cache_dir.parent / 'nopecha-automation.zip'
    _emit('info', 'CAPTCHA', log_label)
    cache_dir.parent.mkdir(parents=True, exist_ok=True)
    _download_file(AUTOMATION_ZIP_URL, zip_path)
    if cache_dir.exists():
        shutil.rmtree(cache_dir)
    _extract_zip(zip_path, cache_dir)
    return _find_unpacked_root(cache_dir)

def ensure_automation_extension(api_key=''):
    with _DOWNLOAD_LOCK:
        cache_dir = extension_cache_dir()
        root = None
        if cache_dir.exists():
            try:
                root = _find_unpacked_root(cache_dir)
            except RuntimeError:
                root = None
        if root is None or not (root / 'manifest.json').is_file():
            root = _download_and_unpack_automation(cache_dir)
        patch_manifest_settings(root, api_key)
        return root.resolve()

def refresh_bundled_extension(api_key=''):
    '''Re-download the latest NopeCHA automation build (Repair setup / LUNADriver).'''

    api_key = str(api_key or os.environ.get('LUNA_NOPECHA_API_KEY') or '').strip()
    with _DOWNLOAD_LOCK:
        cache_dir = extension_cache_dir()
        root = _download_and_unpack_automation(cache_dir, log_label='Updating NopeCHA automation extension to latest release')
        patch_manifest_settings(root, api_key)
        _emit('success', 'CAPTCHA', 'NopeCHA automation extension updated')
        return root.resolve()

def extension_browser_args(extension_path):
    path = str(pathlib.Path(extension_path).resolve())
    return ['--disable-features=DisableDisableExtensionsExceptCommandLineSwitch,DisableLoadExtensionCommandLineSwitch', f'--load-extension={path}', f'--disable-extensions-except={path}']

def prepare_nopecha_for_browser(api_key='', *, bundled_only=None):
    api_key = str(api_key or os.environ.get('LUNA_NOPECHA_API_KEY') or '').strip()
    if bundled_only is None:
        bundled_only = os.environ.get('LUNA_NOPECHA_BUNDLED_ONLY', '1').strip().lower() not in ('0', 'false', 'no', 'off')
    if not bundled_only:
        installed = find_installed_store_extension()
        if installed:
            _emit('info', 'CAPTCHA', 'Using installed NopeCHA extension from your browser profile')
            setup_url = f'https://nopecha.com/setup#{api_key}' if api_key else ''
            return installed.resolve(), setup_url
    extension_dir = ensure_automation_extension(api_key)
    _emit('info', 'CAPTCHA', 'Loaded bundled NopeCHA automation extension for this session')
    return extension_dir, ''

def build_captcha_browser_args(enabled, api_key=''):
    if not enabled:
        return [], ''
    extension_path, setup_url = prepare_nopecha_for_browser(api_key=api_key)
    return extension_browser_args(extension_path), setup_url

