import json
import os
import shutil
import subprocess
import sys

def is_frozen_runner():
    return bool(getattr(sys, 'frozen', False))

def subprocess_env():
    from ssl_bundle import install_urllib_ssl_bundle
    install_urllib_ssl_bundle()
    env = os.environ.copy()
    for key in ('PYTHONHOME', 'PYTHONPATH', 'PYTHONEXECUTABLE', 'PYTHONUSERBASE'):
        env.pop(key, None)
    env['PYTHONUNBUFFERED'] = '1'
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUTF8'] = '1'
    return env

def run_cmd(cmd, **kwargs):
    kwargs.setdefault('env', subprocess_env())
    kwargs.setdefault('encoding', 'utf-8')
    kwargs.setdefault('errors', 'replace')
    return subprocess.run(cmd, **kwargs)

def runtime_root():
    return os.environ.get('LUNA_RUNTIME_DIR', '').strip()

def runtime_python_cmd():
    root = runtime_root()
    if not root:
        return
    if sys.platform == 'win32':
        exe = os.path.join(root, 'Scripts', 'python.exe')
    else:
        exe = os.path.join(root, 'bin', 'python')
    if os.path.isfile(exe):
        return [exe]

def read_python_version(python_cmd):
    try:
        result = run_cmd([*python_cmd, '-c', "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"], capture_output=True, text=True, timeout=20)
        if result.returncode != 0:
            return
        major, minor = result.stdout.strip().split('.', 1)
        return int(major), int(minor)
    except (ValueError, subprocess.TimeoutExpired, OSError):
        return

def python_version_supported(version):
    if not version:
        return False
    major, minor = version
    if major != 3:
        return False
    return (3, 11) <= (major, minor) <= (3, 13)

def remove_managed_runtime(emit=None, reason=''):
    root = runtime_root()
    if not root or not os.path.isdir(root):
        return
    try:
        shutil.rmtree(root)
        if emit:
            detail = reason or 'Removed the old LUNA Python environment. Recreating…'
            emit('info', 'LUNADRIVER', detail)
            return
    except OSError as error:
        if emit:
            emit('error', 'LUNADRIVER', f'Could not reset the LUNA Python environment: {error}')

def is_bad_python_path(path_str):
    lower = str(path_str or '').lower()
    return 'windowsapps' in lower or 'pythonsoftwarefoundation' in lower

def python_install_root(exe_path):
    return os.path.dirname(os.path.abspath(str(exe_path or '')))

def python_install_intact(exe_path):
    """Reject partial Python installs (missing Lib/encodings) that crash with 'No module named encodings'."""

    exe_path = os.path.abspath(str(exe_path or ''))
    if not exe_path or not os.path.isfile(exe_path):
        return False
    exe_dir = os.path.dirname(exe_path)
    base = os.path.basename(exe_dir).lower()
    venv_root = os.path.dirname(exe_dir) if base in ('scripts', 'bin') else exe_dir
    if os.path.isfile(os.path.join(venv_root, 'pyvenv.cfg')):
        return True
    root = exe_dir
    encodings_dir = os.path.join(root, 'Lib', 'encodings')
    if os.path.isdir(encodings_dir):
        return True
    if os.path.isdir(root):
        for name in os.listdir(root):
            if not name.startswith('python'):
                continue
            if name.endswith('.zip'):
                return True
    return False

def describe_broken_python(exe_path):
    root = python_install_root(exe_path)
    return f'Python at {root} is incomplete (missing Lib\\encodings). Uninstall it in Windows Settings → Apps, then install Python 3.12 from https://www.python.org/downloads/ (check Add to PATH).'

def windows_python_executables():
    paths = []
    local = os.environ.get('LOCALAPPDATA', '')
    programs = os.path.join(local, 'Programs', 'Python')
    for folder in ('Python311', 'Python312', 'Python313'):
        exe = os.path.join(programs, folder, 'python.exe')
        if not os.path.isfile(exe):
            continue
        if is_bad_python_path(exe):
            continue
        if python_install_intact(exe):
            paths.append(exe)
    if os.path.isdir(programs):
        for name in sorted(os.listdir(programs)):
            exe = os.path.join(programs, name, 'python.exe')
            if not os.path.isfile(exe):
                continue
            if is_bad_python_path(exe):
                continue
            if not python_install_intact(exe):
                continue
            if exe not in paths:
                paths.append(exe)
    return paths

def managed_python_works(python_cmd):
    if not python_cmd:
        return False
    joined = ' '.join(python_cmd)
    if is_bad_python_path(joined):
        return False
    result = run_cmd([*python_cmd, '--version'], capture_output=True, text=True, timeout=20)
    if result.returncode != 0:
        return False
    enc = run_cmd([*python_cmd, '-c', 'import encodings, sys; assert sys.version_info[:2] >= (3, 11)'], capture_output=True, text=True, timeout=20)
    return enc.returncode == 0

def find_system_python():
    # When the runner is launched with an interpreter that already has the
    # automation dependencies (e.g. the bundled venv), prefer it.
    if sys.executable and python_version_supported(read_python_version([sys.executable])):
        return [sys.executable]
    if sys.platform == 'darwin':
        candidates = []
        for bin_path in ('/Library/Frameworks/Python.framework/Versions/3.12/bin/python3', '/Library/Frameworks/Python.framework/Versions/3.11/bin/python3', '/Library/Frameworks/Python.framework/Versions/3.13/bin/python3', '/opt/homebrew/opt/python@3.12/bin/python3', '/opt/homebrew/opt/python@3.11/bin/python3', '/usr/local/opt/python@3.12/bin/python3', '/usr/local/opt/python@3.11/bin/python3', '/opt/homebrew/bin/python3', '/usr/local/bin/python3', '/usr/bin/python3'):
            if os.path.isfile(bin_path):
                candidates.append([bin_path])
        candidates.extend([['python3'], ['python']])
    elif sys.platform == 'win32':
        candidates = []
        for exe in windows_python_executables():
            candidates.append([exe])
        candidates.extend([['py', '-3.11'], ['py', '-3.12'], ['py', '-3.13'], ['py', '-3']])
    else:
        candidates = [['python3'], ['python']]
    for cmd in candidates:
        try:
            result = run_cmd([*cmd, '--version'], capture_output=True, text=True, timeout=15)
            if result.returncode != 0:
                continue
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
        try:
            if is_bad_python_path(' '.join(cmd)):
                continue
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
        try:
            if cmd:
                if not str(cmd[0]).lower().endswith('.exe') or python_install_intact(cmd[0]):
                    version = read_python_version(cmd)
                    if version:
                        if not python_version_supported(version):
                            continue
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
        try:
            pass
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
        return cmd

def resolve_python_cmd():
    if is_frozen_runner():
        return [sys.executable]
    managed = runtime_python_cmd()
    if managed:
        return managed
    return find_system_python()

def package_installed(python_cmd):
    if is_frozen_runner():
        try:
            import truedriver as td
            assert td
        except Exception:
            return False
        return True
    result = run_cmd([*python_cmd, '-c', 'import truedriver as td; assert td'], capture_output=True, text=True, timeout=45)
    return result.returncode == 0

def curl_cffi_requests_ready(python_cmd):
    '''Detect broken curl_cffi installs (namespace folder missing requests/).'''

    if is_frozen_runner():
        try:
            from curl_cffi import requests
        except Exception:
            return False
        return True
    result = run_cmd([*python_cmd, '-c', 'from curl_cffi import requests'], capture_output=True, text=True, timeout=45)
    return result.returncode == 0

def automation_extra_deps_ready(python_cmd):
    '''Packages needed for Discord API / SOCKS relay / Gateway bootstrap.'''

    if is_frozen_runner():
        try:
            import certifi
            from curl_cffi import requests
            import socks
            import websocket
        except Exception:
            return False
        return True
    result = run_cmd([*python_cmd, '-c', 'from curl_cffi import requests; import socks, websocket, certifi'], capture_output=True, text=True, timeout=45)
    return result.returncode == 0

def automation_extra_deps_error(python_cmd):
    result = run_cmd([*python_cmd, '-c', "import importlib\nfor name in ('curl_cffi', 'socks', 'websocket', 'certifi'):\n    try:\n        importlib.import_module(name)\n    except Exception as exc:\n        print(f'{name}: {exc}')"], capture_output=True, text=True, timeout=45)
    return (result.stdout or result.stderr or '').strip()

def package_ready(python_cmd):
    return package_installed(python_cmd)

def ensure_automation_packages(python_cmd, emit):
    '''Install/upgrade truedriver, curl_cffi, PySocks from requirements.txt.'''

    if not python_cmd:
        return False
    if package_ready(python_cmd) and automation_extra_deps_ready(python_cmd):
        return True
    if package_ready(python_cmd) and not curl_cffi_requests_ready(python_cmd):
        emit('warning', 'LUNADRIVER', 'curl_cffi install looks broken (missing requests module) — reinstalling…')
        if ensure_pip(python_cmd, emit):
            pip_install_packages(python_cmd, ['--force-reinstall', 'curl_cffi>=0.7.0'], (lambda line: emit('info', 'LUNADRIVER', line)))
            if automation_extra_deps_ready(python_cmd):
                return True
    if not ensure_pip(python_cmd, emit):
        return False
    emit('info', 'LUNADRIVER', 'Installing Python automation packages (truedriver, curl_cffi, websocket-client, …)…')
    code = pip_install_automation_deps(python_cmd, (lambda line: emit('info', 'LUNADRIVER', line)))
    if package_ready(python_cmd) and automation_extra_deps_ready(python_cmd):
        return True
    if package_ready(python_cmd) and not automation_extra_deps_ready(python_cmd):
        emit('info', 'LUNADRIVER', 'Installing curl_cffi, PySocks, websocket-client…')
        code = pip_install_packages(python_cmd, ['curl_cffi>=0.7.0', 'PySocks>=1.7.1', 'websocket-client>=1.6.0'], (lambda line: emit('info', 'LUNADRIVER', line)))
        if not curl_cffi_requests_ready(python_cmd):
            emit('info', 'LUNADRIVER', 'Force reinstalling curl_cffi…')
            pip_install_packages(python_cmd, ['--force-reinstall', 'curl_cffi>=0.7.0'], (lambda line: emit('info', 'LUNADRIVER', line)))
        if not automation_extra_deps_ready(python_cmd):
            detail = automation_extra_deps_error(python_cmd)
            if detail:
                emit('error', 'LUNADRIVER', f'Python packages installed but import failed: {detail[:320]}')
        return code == 0 and automation_extra_deps_ready(python_cmd)
    return code == 0 and package_ready(python_cmd)

def _expand(path):
    return os.path.expandvars(os.path.expanduser(path))

def browser_candidate_paths():
    if sys.platform == 'win32':
        return {'Chrome': ['%ProgramFiles%\\Google\\Chrome\\Application\\chrome.exe', '%ProgramFiles(x86)%\\Google\\Chrome\\Application\\chrome.exe', '%LocalAppData%\\Google\\Chrome\\Application\\chrome.exe'], 'Brave': ['%ProgramFiles%\\BraveSoftware\\Brave-Browser\\Application\\brave.exe', '%ProgramFiles(x86)%\\BraveSoftware\\Brave-Browser\\Application\\brave.exe', '%LocalAppData%\\BraveSoftware\\Brave-Browser\\Application\\brave.exe'], 'Chromium': ['%ProgramFiles%\\Google\\Chrome\\Application\\chrome.exe', '%LocalAppData%\\Google\\Chrome\\Application\\chrome.exe', '%ProgramFiles%\\Chromium\\Application\\chrome.exe', '%LocalAppData%\\Chromium\\Application\\chrome.exe']}
    if sys.platform == 'darwin':
        return {'Chrome': ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'], 'Brave': ['/Applications/Brave Browser.app/Contents/MacOS/Brave Browser'], 'Chromium': ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/Applications/Chromium.app/Contents/MacOS/Chromium']}
    return {'Chrome': ['/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser'], 'Brave': ['/usr/bin/brave-browser', '/snap/bin/brave'], 'Chromium': ['/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome']}

def find_browser_executable(browser_name):
    paths = browser_candidate_paths().get(browser_name, [])
    for pattern in paths:
        candidate = _expand(pattern)
        if not candidate:
            continue
        if not os.path.isfile(candidate):
            continue
        return candidate

def browser_installed_for(browser_name):
    return find_browser_executable(browser_name) is not None

def automation_ready(browser_name):
    return browser_installed_for(browser_name)

def requirements_file_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'requirements.txt')

def pip_ready(python_cmd):
    if not python_cmd:
        return False
    result = run_cmd([*python_cmd, '-m', 'pip', '--version'], capture_output=True, text=True, timeout=60)
    return result.returncode == 0

def ensure_pip(python_cmd, emit):
    if pip_ready(python_cmd):
        return True
    emit('info', 'LUNADRIVER', 'Bootstrapping pip in the LUNA Python environment…')
    for extra in ['--upgrade'], ['--default-pip'], []:
        result = run_cmd([*python_cmd, '-m', 'ensurepip', *extra], capture_output=True, text=True, timeout=180)
        if pip_ready(python_cmd):
            emit('success', 'LUNADRIVER', 'pip is ready')
            return True
        detail = (result.stderr or result.stdout or '').strip()
        if not detail:
            continue
        if 'No module named ensurepip' in detail:
            break
    try:
        import tempfile
        import urllib.request
        from ssl_bundle import secure_urlopen
        with tempfile.NamedTemporaryFile(suffix='.py', delete=False) as handle:
            get_pip_path = handle.name
    except Exception as error:
        emit('warning', 'LUNADRIVER', f'Could not download get-pip.py ({error})')
    with open(get_pip_path, 'wb') as out:
        out.write(data)
    result = run_cmd([*python_cmd, get_pip_path], capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or '').strip()
        if detail:
            try:
                try:
                    request = urllib.request.Request('https://bootstrap.pypa.io/get-pip.py', headers={'User-Agent': 'LUNA-Token-Gen/1.0'})
                    with secure_urlopen(request, timeout=120) as response:
                        data = response.read()
                finally:
                    emit('warning', 'LUNADRIVER', detail[:320])
            finally:
                try:
                    os.unlink(get_pip_path)
                except OSError:
                    pass
                if pip_ready(python_cmd):
                    emit('success', 'LUNADRIVER', 'pip is ready')
    return True

def pip_install_packages(python_cmd, packages, emit_line):
    cmd = [*python_cmd, '-m', 'pip', 'install', '-U', *packages]
    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', env=subprocess_env())
    for line in process.stdout:
        line = line.strip()
        if line:
            emit_line(line)
    return process.wait()

def pip_install_automation_deps(python_cmd, emit_line):
    req = requirements_file_path()
    if not os.path.isfile(req):
        emit_line('requirements.txt not found; installing truedriver only.')
        cmd = [*python_cmd, '-m', 'pip', 'install', '-U', 'truedriver']
    else:
        cmd = [*python_cmd, '-m', 'pip', 'install', '-U', '-r', req]
    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', env=subprocess_env())
    for line in process.stdout:
        line = line.strip()
        if line:
            emit_line(line)
    return process.wait()

def pip_install_truedriver(python_cmd, emit_line):
    '''Backward-compatible alias.'''

    return pip_install_automation_deps(python_cmd, emit_line)

def ensure_managed_python(emit):
    if is_frozen_runner():
        cmd = [sys.executable]
        if package_ready(cmd) and automation_extra_deps_ready(cmd):
            return cmd
        emit('error', 'LUNADRIVER', 'Bundled LUNA automation is damaged or incomplete. Reinstall LUNA Token Gen from your licence download.')
        return
    root = runtime_root()
    managed = runtime_python_cmd()
    if managed:
        if not managed_python_works(managed):
            remove_managed_runtime(emit, reason='Removed a broken LUNA Python environment (Windows Store Python stub). Recreating with python.org Python…')
            managed = None
        else:
            managed_version = read_python_version(managed)
            if managed_version and not python_version_supported(managed_version):
                remove_managed_runtime(emit)
                managed = None
    if managed and package_ready(managed) and automation_extra_deps_ready(managed):
        return managed
    if not root:
        system = find_system_python()
        if system and package_ready(system) and automation_extra_deps_ready(system):
            return system
        if system and ensure_automation_packages(system, emit):
            return system
        return system
    if managed:
        if not package_ready(managed):
            if not ensure_pip(managed, emit):
                remove_managed_runtime(emit, reason='Removed LUNA environment without pip — click Setup LUNADriver once more.')
                return
            if not ensure_automation_packages(managed, emit):
                emit('error', 'LUNADRIVER', 'Could not install LUNADriver. Check your internet connection and try again.')
                return
            return managed
        if not (automation_extra_deps_ready(managed) or ensure_automation_packages(managed, emit)):
            detail = automation_extra_deps_error(managed)
            message = 'LUNA Python packages could not be loaded. Install Python 3.12 from python.org, then Token Gen Settings → Repair setup.'
            if detail:
                message = f'{message} ({detail[:200]})'
            emit('error', 'LUNADRIVER', message)
            return
        return managed
    system = find_system_python()
    if not system:
        local = os.environ.get('LOCALAPPDATA', '')
        programs = os.path.join(local, 'Programs', 'Python')
        for folder in ('Python311', 'Python312', 'Python313'):
            exe = os.path.join(programs, folder, 'python.exe')
            if not os.path.isfile(exe):
                continue
            if python_install_intact(exe):
                continue
            emit('error', 'LUNADRIVER', describe_broken_python(exe))
            return
        emit('error', 'LUNADRIVER', 'Python 3.11ΓÇô3.13 is required for setup (3.14 is not supported yet). Install Python 3.12 from python.org, restart LUNA, then run Setup LUNADriver.')
        return
    emit('info', 'LUNADRIVER', 'Creating LUNA automation environment (one-time)…')
    os.makedirs(os.path.dirname(root) or '.', exist_ok=True)
    venv_args = [*system, '-m', 'venv']
    if sys.version_info >= (3, 12):
        venv_args.append('--upgrade-deps')
    venv_args.append(root)
    venv_result = run_cmd(venv_args, capture_output=True, text=True, timeout=180)
    if venv_result.returncode != 0:
        detail = (venv_result.stderr or venv_result.stdout or '').strip()
        emit('error', 'LUNADRIVER', f'Could not create the LUNA environment. {detail}'.strip())
        return
    managed = runtime_python_cmd()
    if not managed:
        emit('error', 'LUNADRIVER', 'LUNA environment was created but Python was not found inside it.')
        return
    if not ensure_pip(managed, emit):
        remove_managed_runtime(emit, reason='Removed LUNA environment without pip — recreating on next setup.')
        return
    if not ensure_automation_packages(managed, emit):
        emit('error', 'LUNADRIVER', 'Could not install LUNADriver. Check your internet connection and try again.')
        return
    return managed

def runner_python_matches_managed():
    managed = runtime_python_cmd()
    if not managed or not managed_python_works(managed):
        return True
    managed_exe = os.path.normcase(os.path.abspath(managed[0]))
    current_exe = os.path.normcase(os.path.abspath(sys.executable))
    return managed_exe == current_exe

def ensure_runner_interpreter(emit):
    '''
    Electron may start luna_runner.py with system ``py -3.11`` while packages
    (truedriver) are installed only in %APPDATA%/luna-token-gen/python-runtime.
    Re-launch this script under the managed venv when they differ.
    '''

    if is_frozen_runner():
        return ensure_managed_python(emit) is not None
    python_cmd = ensure_managed_python(emit)
    if not python_cmd:
        return False
    if runner_python_matches_managed():
        return True
    emit('info', 'LUNADRIVER', 'Using LUNA Python environment (truedriver and automation packages).')
    code = run_cmd([*python_cmd, *sys.argv]).returncode
    raise SystemExit(code)

def build_status(browser_name='Brave'):
    python_cmd = resolve_python_cmd()
    if not python_cmd:
        return {'type': 'status', 'pythonAvailable': False, 'packageInstalled': False, 'browserInstalled': False, 'chromeInstalled': False, 'braveInstalled': False, 'browserPath': '', 'message': 'Python 3 was not found. Install Python 3.11+ from python.org (or Homebrew), restart LUNA, then click Setup LUNADriver.'}
    pkg = package_ready(python_cmd)
    chrome = find_browser_executable('Chrome')
    brave = find_browser_executable('Brave')
    engine = 'Brave' if browser_name == 'Brave' else 'Chromium'
    browser_path = find_browser_executable(engine)
    browser_ok = bool(browser_path)
    if browser_ok and pkg:
        message = 'Ready to automate with LUNADriver.'
    elif not browser_path:
        label = 'Brave' if engine == 'Brave' else 'Google Chrome'
        message = f'Install {label} on this PC, then click Setup LUNADriver.'
    elif not pkg:
        message = 'Click Setup LUNADriver to install automation tools.'
    else:
        message = 'Setup required.'
    if is_frozen_runner():
        return {'type': 'status', 'pythonAvailable': True, 'packageInstalled': pkg, 'browserInstalled': browser_ok and pkg, 'chromeInstalled': bool(chrome), 'braveInstalled': bool(brave), 'browserPath': browser_path or '', 'pythonVersion': f'Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro} (bundled)', 'message': message}
    return {'type': 'status', 'pythonAvailable': True, 'packageInstalled': pkg, 'browserInstalled': browser_ok and pkg, 'chromeInstalled': bool(chrome), 'braveInstalled': bool(brave), 'browserPath': browser_path or '', 'pythonVersion': (run_cmd([*python_cmd, '--version'], capture_output=True, text=True, timeout=15).stdout or '').strip(), 'message': message}

# WARNING: Decompyle incomplete
