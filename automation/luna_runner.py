import json
import os
import sys
import threading
import time
from concurrent.futures import (ThreadPoolExecutor, as_completed, wait, FIRST_COMPLETED)
from ssl_bundle import install_urllib_ssl_bundle
install_urllib_ssl_bundle()
from runtime_gate import verify_runtime_gate
from discord_register import (SessionStopped, emit, run_registration)
from account_builder import (build_account, supports_auto_email_verify, uses_cybertemp, uses_gmail_alias, uses_luna_mail, uses_own_mail)
from luna_runtime import (automation_ready, build_status, ensure_automation_packages, ensure_managed_python, ensure_runner_interpreter, find_browser_executable, package_ready, resolve_python_cmd)
from token_output import (append_token_to_file, format_token_line, should_save_to_file)
from session_control import (clear_stop, install_stop_handlers, request_viewer_stop, should_stop)
from token_login import run_token_login
from proxy_config import (parse_proxy_lines, proxy_for_task_index, proxy_log_label, describe_proxy_parse)

def _release_temp_inbox(account):
    if not account:
        return
    source = account.get('email_source')
    email = str(account.get('email') or '').strip()
    if not email:
        return
    if source == 'cybertemp':
        from cybertemp_client import CyberTempError, release_inbox
        try:
            if release_inbox(email):
                emit('info', 'CYBERTEMP', f'Released inbox {email} (freed active slot)')
                return
            emit('warning', 'CYBERTEMP', f'Could not release inbox {email}')
            return
        except CyberTempError as error:
            emit('warning', 'CYBERTEMP', f'Inbox cleanup failed: {error}')
        return
    if source == 'own_mail':
        from own_domain_mail import release_inbox
        if release_inbox(email):
            emit('info', 'OWNMAIL', f'Deleted inbox {email}')
        return
    if source == 'gmail_alias':
        return

def apply_config_secrets(config):
    '''Bridge UI config secrets into the env vars the automation modules read.'''

    config = config or {}
    captcha_provider = str(config.get('captchaProvider') or '').strip()
    provider_key = captcha_provider.lower().replace(' ', '').replace('-', '')
    if captcha_provider:
        os.environ['LUNA_CAPTCHA_PROVIDER'] = captcha_provider
    captcha_key = str(config.get('captchaApiKey') or '').strip()
    if captcha_key:
        if provider_key == 'nonecap':
            os.environ['LUNA_NONECAP_API_KEY'] = captcha_key
        elif provider_key == 'nopecha':
            os.environ['LUNA_NOPECHA_API_KEY'] = captcha_key
    phone_key = str(config.get('phoneApiKey') or '').strip()
    if phone_key:
        phone_provider = str(config.get('phoneProvider') or 'HeroSMS').strip().lower().replace(' ', '').replace('-', '')
        if phone_provider in ('5sim', 'fivesim'):
            os.environ['LUNA_5SIM_API_KEY'] = phone_key
        elif phone_provider in ('smsnitro', 'nitro'):
            os.environ['LUNA_SMSNITRO_API_KEY'] = phone_key
        else:
            os.environ['LUNA_HEROSMS_API_KEY'] = phone_key
    cybertemp_key = str(config.get('cybertempApiKey') or '').strip()
    if cybertemp_key:
        os.environ['LUNA_CYBERTEMP_API_KEY'] = cybertemp_key

def load_runner_config():
    '''Config from LUNA_CONFIG_FILE (large payloads) or argv JSON (legacy / small).'''

    config_path = os.environ.get('LUNA_CONFIG_FILE', '').strip()
    if config_path and os.path.isfile(config_path):
        with open(config_path, encoding='utf-8-sig') as handle:
            config = json.load(handle)
        apply_config_secrets(config)
        return config
    if len(sys.argv) > 2:
        raw = sys.argv[2]
        if os.path.isfile(raw):
            with open(raw, encoding='utf-8-sig') as handle:
                config = json.load(handle)
        else:
            config = json.loads(raw)
        apply_config_secrets(config)
        return config
    return {}

def public_account_payload(account, status=None):
    token = account.get('token', '')
    resolved_status = status or account.get('status') or ('valid' if token else 'pending')
    return {'email': account.get('email', ''), 'username': account.get('username', ''), 'password': account.get('password', ''), 'display_name': account.get('display_name', ''), 'token': token, 'fingerprint': account.get('fingerprint', ''), 'status': resolved_status}

def emit_progress(step, total, label):
    print(json.dumps({'type': 'progress', 'step': step, 'total': total, 'label': label}), flush=True)

def refresh_captcha_extension_caches(emit_fn=emit):
    '''Pull latest bundled NoneCap / NopeCHA extensions (Repair setup).'''

    try:
        from nonecap_extension import refresh_bundled_extension
        refresh_bundled_extension()
    except Exception as exc:
        emit_fn('warning', 'CAPTCHA', f'NoneCap extension update failed: {exc}')
    try:
        from nopecha_extension import refresh_bundled_extension
        refresh_bundled_extension()
    except Exception as exc:
        emit_fn('warning', 'CAPTCHA', f'NopeCHA extension update failed: {exc}')

_OUTPUT_FILE_LOCK = threading.Lock()

def cmd_status():
    browser = 'Brave'
    if len(sys.argv) > 2:
        try:
            payload = json.loads(sys.argv[2])
            browser = payload.get('browser', browser)
        except json.JSONDecodeError:
            pass
    print(json.dumps(build_status(browser)), flush=True)
    return 0

def cmd_setup(config):
    browser = config.get('browser', 'Brave')
    emit_progress(1, 4, 'Preparing LUNA automation environment…')
    python_cmd = ensure_managed_python(emit)
    if not python_cmd:
        print(json.dumps({'type': 'done', 'success': False, 'message': 'Setup could not start. Install Python 3.11+ if this is your first run.'}), flush=True)
        return 1
    if not ensure_automation_packages(python_cmd, emit):
        message = 'LUNADriver could not be installed. Check your internet connection and try Setup again.'
        emit('error', 'LUNADRIVER', message)
        print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
        return 1
    emit_progress(2, 4, 'LUNADriver installed.')
    if not package_ready(python_cmd):
        message = 'LUNADriver could not be installed. Check your internet connection and try Setup again.'
        emit('error', 'LUNADRIVER', message)
        print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
        return 1
    emit_progress(3, 4, 'Updating captcha extensions…')
    refresh_captcha_extension_caches(emit)
    engine = 'Brave' if browser == 'Brave' else 'Chromium'
    browser_path = find_browser_executable(engine)
    if not browser_path:
        label = 'Brave' if engine == 'Brave' else 'Google Chrome'
        message = f'Install {label} on this computer, then run Setup again.'
        emit('error', 'LUNADRIVER', message)
        print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
        return 1
    emit_progress(4, 4, 'Automation is ready.')
    emit('success', 'LUNADRIVER', f'Using browser at {browser_path}')
    print(json.dumps({'type': 'done', 'success': True, 'browserInstalled': True, 'message': 'LUNADriver is ready. Start generating on Token Gen.'}), flush=True)
    return 0

def cmd_register(config):
    clear_stop()
    install_stop_handlers()
    browser_name = config.get('browser', 'Brave')
    registration_method = str(config.get('registrationMethod') or 'browser').strip()
    from captcha_provider import normalize_registration_method, registration_uses_browser
    reg_method = normalize_registration_method(registration_method)
    uses_browser = registration_uses_browser(reg_method)
    python_cmd = ensure_managed_python(emit)
    if not python_cmd:
        message = 'LUNA Python environment is not ready. Open Token Gen Settings → Repair setup. On Mac, use Python 3.11ΓÇô3.12 from python.org (not 3.14).'
        emit('error', 'GENERATOR', message)
        print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
        return 1
    if not package_ready(python_cmd):
        emit('info', 'LUNADRIVER', 'LUNADriver missing in the LUNA environment. Installing now…')
        if not (ensure_automation_packages(python_cmd, emit) and package_ready(python_cmd)):
            message = 'LUNADriver is not installed. Click Setup LUNADriver in Token Gen Settings.'
            emit('error', 'GENERATOR', message)
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
    if uses_browser and not automation_ready(browser_name):
        label = 'Brave' if browser_name == 'Brave' else 'Google Chrome'
        message = f'Install {label}, then run Setup LUNADriver in settings.'
        emit('error', 'GENERATOR', message)
        print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
        return 1
    if not uses_browser:
        emit('info', 'GENERATOR', 'Registration method: Discord API (no browser for signup)')
        if not bool(config.get('proxiesEnabled')):
            emit('warning', 'GENERATOR', 'Proxies are OFF — API signup uses your home IP; NoneCap will not share that IP unless you enable proxies (HTTP :8080 or SOCKS5 :1080). Expect captcha failures or rate limits.')
    generate_infinite = bool(config.get('generateInfinite'))
    if generate_infinite:
        token_count = 0
    else:
        token_count = max(1, int(config.get('tokenCount', 1)))
    wait_enabled = bool(config.get('waitEnabled'))
    wait_time = max(1, int(config.get('waitTime', 5)))
    verify_email = supports_auto_email_verify(config.get('emailProvider')) and bool(config.get('verifyToken'))
    raw_verify_method = str(config.get('emailVerifyMethod') or 'browser').strip().lower()
    email_verify_method = raw_verify_method if raw_verify_method in ('browser', 'http') else 'browser'
    if uses_luna_mail(config.get('emailProvider')) and verify_email:
        emit('info', 'GENERATOR', 'Token Verify enabled — LUNA Mail link will be opened')
    elif uses_cybertemp(config.get('emailProvider')) and verify_email:
        emit('info', 'GENERATOR', 'Token Verify enabled — CyberTemp verification link will be opened')
    elif uses_own_mail(config.get('emailProvider')) and verify_email:
        emit('info', 'GENERATOR', 'Token Verify enabled — own-domain verification link will be opened')
    elif uses_gmail_alias(config.get('emailProvider')) and verify_email:
        emit('info', 'GENERATOR', 'Token Verify enabled — Gmail alias verification link will be opened')
    elif supports_auto_email_verify(config.get('emailProvider')):
        emit('info', 'GENERATOR', 'Token Verify disabled — skipping email verification link')
    if uses_cybertemp(config.get('emailProvider')):
        cybertemp_key = os.environ.get('LUNA_CYBERTEMP_API_KEY', '').strip()
        if not cybertemp_key:
            message = 'CyberTemp is selected but the API key is missing.'
            emit('error', 'GENERATOR', message)
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
    if uses_own_mail(config.get('emailProvider')):
        missing = [name for name in ('LUNA_OWN_MAIL_BASE_URL', 'LUNA_OWN_MAIL_API_KEY', 'LUNA_OWN_MAIL_DOMAINS') if not os.environ.get(name, '').strip()]
        if missing:
            message = f'Own-domain mail is selected but {", ".join(missing)} is missing.'
            emit('error', 'GENERATOR', message)
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
    if uses_gmail_alias(config.get('emailProvider')):
        missing = [name for name in ('LUNA_GMAIL_ADDRESS', 'LUNA_GMAIL_APP_PASSWORD') if not os.environ.get(name, '').strip()]
        if missing:
            message = f'Gmail alias is selected but {", ".join(missing)} is missing.'
            emit('error', 'GENERATOR', message)
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
    phone_enabled = bool(config.get('phoneVerificationEnabled'))
    phone_country = (config.get('phoneCountry') or 'US').strip() or 'US'
    phone_provider = str(config.get('phoneProvider') or 'HeroSMS').strip() or 'HeroSMS'
    normalized_phone_provider = phone_provider.lower().replace(' ', '').replace('-', '')
    if normalized_phone_provider == 'smspool':
        normalized_phone_provider = 'herosms'
        phone_provider = 'HeroSMS'
    if phone_enabled:
        if normalized_phone_provider in ('herosms', 'hero'):
            provider_id = 'HeroSMS'
            env_name = 'LUNA_HEROSMS_API_KEY'
        elif normalized_phone_provider in ('5sim', 'fivesim'):
            provider_id = '5sim'
            env_name = 'LUNA_5SIM_API_KEY'
        elif normalized_phone_provider in ('smsnitro', 'nitro'):
            provider_id = 'SMSNitro'
            env_name = 'LUNA_SMSNITRO_API_KEY'
        else:
            provider_id = 'HeroSMS'
            env_name = 'LUNA_HEROSMS_API_KEY'
        sms_key = os.environ.get(env_name, '').strip()
        if not sms_key:
            message = f'Phone verification is enabled but {provider_id} API key is missing.'
            emit('error', 'GENERATOR', message)
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
        emit('info', 'PHONE', f'Phone verification enabled ({provider_id})')
    captcha_enabled = bool(config.get('captchaEnabled'))
    captcha_provider = str(config.get('captchaProvider') or 'NopeCHA').strip() or 'NopeCHA'
    os.environ['LUNA_CAPTCHA_PROVIDER'] = captcha_provider
    if captcha_enabled:
        from captcha_provider import uses_nonecap_extension, uses_nopecha_extension
        if uses_nonecap_extension():
            captcha_key = os.environ.get('LUNA_NONECAP_API_KEY', '').strip()
            label = 'NoneCap'
        else:
            captcha_key = os.environ.get('LUNA_NOPECHA_API_KEY', '').strip()
            label = 'NopeCHA'
        if not captcha_key:
            message = f'Captcha solver is enabled but {label} API key is missing.'
            emit('error', 'GENERATOR', message)
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
        if not uses_browser:
            if not uses_nonecap_extension():
                message = 'Discord API registration requires NoneCap (API hCaptcha tokens).'
                emit('error', 'GENERATOR', message)
                print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
                return 1
            emit('info', 'CAPTCHA', 'NoneCap API will solve hCaptcha for Discord API register')
        elif uses_nonecap_extension():
            emit('info', 'CAPTCHA', 'NoneCap extension will load with the registration browser')
        elif uses_nopecha_extension():
            emit('info', 'CAPTCHA', 'NopeCHA extension will load with the registration browser')
    if not uses_browser:
        if phone_enabled:
            emit('info', 'PHONE', 'Phone verification will run in Chrome after API signup')
    if should_save_to_file(config):
        emit('info', 'GENERATOR', f'Saving tokens to {config.get('tokenOutputPath')}')
    humanize_pfp = bool(config.get('humanizeProfilePic'))
    profile_folder = (config.get('profilePicsFolder') or '').strip()
    if humanize_pfp:
        if profile_folder:
            folder_path = __import__('pathlib').Path(profile_folder)
            if not folder_path.is_dir():
                message = 'Profile pictures folder does not exist.'
                emit('error', 'GENERATOR', message)
                print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
                return 1
            from profile_humanize import list_profile_images
            if not list_profile_images(profile_folder):
                message = 'Profile pictures folder has no supported images (png, jpg, gif, webp).'
                emit('error', 'GENERATOR', message)
                print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
                return 1
            emit('info', 'HUMANIZE', 'Profile picture upload enabled (local folder)')
        else:
            emit('info', 'HUMANIZE', 'Profile picture upload enabled — random web download (no API key) after verification')
    username_method = str(config.get('usernameMethod') or 'Generate Random String').strip()
    usernames_path = (config.get('usernamesPath') or '').strip()
    if username_method == 'Use Custom usernames.txt':
        if not usernames_path:
            message = 'Custom usernames are enabled but no usernames.txt file was selected.'
            emit('error', 'GENERATOR', message)
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
        from account_builder import load_usernames_from_file
        try:
            username_count = len(load_usernames_from_file(usernames_path))
        except Exception as error:
            message = str(error)
            emit('error', 'GENERATOR', message)
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
        if not generate_infinite:
            if username_count < token_count:
                message = f'usernames.txt has {username_count} username(s) but you requested {token_count} task(s).'
                emit('error', 'GENERATOR', message)
                print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
                return 1
        emit('info', 'GENERATOR', f'Using custom usernames from file ({username_count} available)')
        if generate_infinite:
            emit('warning', 'GENERATOR', 'Infinite mode with custom usernames stops when the file runs out of names.')
    elif username_method == 'Generate Real Usernames':
        emit('info', 'GENERATOR', 'Usernames: realistic random names')
    else:
        emit('info', 'GENERATOR', 'Usernames: random strings')
    join_servers = bool(config.get('joinServersEnabled'))
    server_invites_path = (config.get('serverInvitesPath') or '').strip()
    server_invites = []
    if join_servers:
        if not server_invites_path:
            message = 'Join Servers is enabled but no invites .txt file was selected.'
            emit('error', 'GENERATOR', message)
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
        from server_join import load_server_invites_from_file
        try:
            server_invites = load_server_invites_from_file(server_invites_path)
        except Exception as error:
            message = str(error)
            emit('error', 'GENERATOR', message)
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
        emit('info', 'JOIN', f'Loaded {len(server_invites)} server invite(s) from file')
        if not phone_enabled:
            emit('warning', 'JOIN', 'Phone verification is off — enable it so joining a server can trigger SMS verify as intended.')
        if not generate_infinite:
            if len(server_invites) < token_count:
                emit('info', 'JOIN', f'Only {len(server_invites)} invite(s) — tasks will reuse invites in order.')
    if generate_infinite:
        emit('info', 'GENERATOR', 'Infinite generation — runs until you press Stop')
    else:
        emit('info', 'GENERATOR', f'Starting {token_count} registration task(s)')
    try:
        requested_threads = max(1, int(config.get('threadCount') or 1))
    except (TypeError, ValueError):
        requested_threads = 1
    proxies_enabled = bool(config.get('proxiesEnabled'))
    proxy_lines = parse_proxy_lines(config.get('proxyList'))
    concurrent_allowed = proxies_enabled and len(proxy_lines) > 0
    if not proxies_enabled:
        if token_count > 1 or generate_infinite:
            emit('warning', 'GENERATOR', 'No proxies — Discord/hCaptcha usually gets stricter after the first signup on the same IP. Use residential proxies and/or enable Wait between tasks (30ΓÇô120+ seconds).')
    if requested_threads > 1 and not concurrent_allowed:
        if not proxies_enabled:
            reason = 'Enable proxies in Token Gen settings to run multiple browsers at once.'
        else:
            reason = 'Add at least one HTTP proxy to use concurrent browsers.'
        emit('warning', 'GENERATOR', f'Threads set to {requested_threads} — {reason} Running 1 browser.')
        thread_count = 1
    else:
        thread_count = min(requested_threads, 16) if generate_infinite else min(requested_threads, token_count, 16)
        if not generate_infinite:
            if requested_threads > 1 and token_count < requested_threads:
                emit('warning', 'GENERATOR', f'Threads set to {requested_threads} but only {token_count} token(s) queued — running {thread_count} browser(s). Increase tokens to match threads.')
    if thread_count > 1:
        if generate_infinite:
            emit('info', 'GENERATOR', f'Concurrent infinite mode: {thread_count} browser workers (proxies enabled)')
        else:
            emit('info', 'GENERATOR', f'Concurrent mode: {thread_count} browser workers for {token_count} task(s) (proxies enabled)')
        if len(proxy_lines) < thread_count:
            emit('warning', 'GENERATOR', f'Only {len(proxy_lines)} proxy line(s) — browsers will share proxies when tasks exceed the list.')
    elif wait_enabled:
        emit('info', 'GENERATOR', f'Sequential mode with {wait_time}s delay between tasks')
    registration_options = {'browser_name': browser_name, 'verify_email': verify_email, 'email_verify_method': email_verify_method, 'phone_verification': phone_enabled, 'phone_country': phone_country, 'phone_verify_use_proxy': bool(config.get('phoneVerificationUseProxy', True)), 'save_fingerprint': bool(config.get('saveFingerprint')), 'humanize_profile_pic': humanize_pfp, 'profile_pics_folder': profile_folder, 'captcha_solver_enabled': captcha_enabled, 'registration_method': reg_method, 'token_count': token_count if not generate_infinite else 0, 'generate_infinite': generate_infinite, 'join_servers_enabled': join_servers}
    event_total = 0 if generate_infinite else token_count
    def run_task(index):
        if should_stop():
            return {'state': 'stopped', 'index': index}
        task_number = index + 1
        registration_task_count = task_number if generate_infinite else token_count
        if generate_infinite:
            emit('info', 'GENERATOR', f'Task {task_number} started')
        else:
            emit('info', 'GENERATOR', f'Task {task_number} of {token_count} started')
        account = None
        try:
            account = build_account(config, task_index=index)
        except Exception as error:
            emit('error', 'GENERATOR', str(error))
            print(json.dumps({'type': 'task_failed', 'index': task_number, 'total': event_total, 'account': public_account_payload({'username': 'unknown', 'email': '', 'password': ''}, status='invalid'), 'message': str(error)}), flush=True)
            return {'state': 'failed', 'index': index, 'message': str(error)}
        if account.get('email_source') == 'luna_mail':
            emit('info', 'LUNAMAIL', f'Created inbox {account['email']}')
        elif account.get('email_source') == 'cybertemp':
            emit('info', 'CYBERTEMP', f'Created Discord inbox {account['email']}')
        elif account.get('email_source') == 'own_mail':
            emit('info', 'OWNMAIL', f'Created inbox {account['email']}')
        elif account.get('email_source') == 'gmail_alias':
            emit('info', 'GMAIL', f'Using alias {account['email']}')
        emit('info', 'GENERATOR', f'Registering username {account.get('username', '')}')
        task_invite_link = ''
        if join_servers and server_invites:
            from server_join import pick_server_invite_for_task
            task_invite_link = pick_server_invite_for_task(server_invites, task_number)
            emit('info', 'JOIN', f'Task {task_number} invite: {task_invite_link}')
        task_proxy = None
        if proxies_enabled and proxy_lines:
            line = proxy_lines[index % len(proxy_lines)]
            task_proxy = proxy_for_task_index(proxy_lines, index)
            emit('info', 'PROXY', f'Task {task_number}: {proxy_log_label(task_proxy)}')
            emit('info', 'PROXY', f'Task {task_number} parse: {describe_proxy_parse(line)}')
            if isinstance(task_proxy, str):
                emit('warning', 'PROXY', 'Proxy format not recognized — use user:pass@host:port or host:port:user:pass (Nettify dashboard format).')
            else:
                from luna_proxy_auth import run_proxy_preflight
                if not run_proxy_preflight(line):
                    emit('error', 'PROXY', 'Proxy preflight failed — fix Nettify line or network before Discord will load.')
        elif not uses_browser:
            emit('info', 'PROXY', f'Task {task_number}: direct connection (no proxy)')
        print(json.dumps({'type': 'task_start', 'index': task_number, 'total': event_total, 'account': public_account_payload(account, status='pending')}), flush=True)
        try:
            account = run_registration(
                account=account,
                headless=False,
                task_index=task_number,
                task_count=registration_task_count,
                proxy=task_proxy,
                join_servers_enabled=join_servers,
                server_invite_link=task_invite_link,
                **{
                    key: registration_options[key]
                    for key in registration_options
                    if key not in ('token_count', 'generate_infinite', 'join_servers_enabled')
                },
            )
        except SessionStopped:
            _release_temp_inbox(account)
            return {'state': 'stopped', 'index': index}
        except Exception as error:
            emit('error', 'DISCORD', f'Registration failed: {error}')
            print(json.dumps({'type': 'task_failed', 'index': task_number, 'total': event_total, 'account': public_account_payload(account, status='invalid'), 'message': str(error)}), flush=True)
            _release_temp_inbox(account)
            return {'state': 'failed', 'index': index, 'message': str(error)}
        saved_to_file = False
        output_line = ''
        try:
            with _OUTPUT_FILE_LOCK:
                saved_to_file = append_token_to_file(config, account)
                output_line = format_token_line(account, save_email=bool(config.get('saveEmail', True)), save_password=bool(config.get('savePassword', True)), save_token=bool(config.get('saveToken', True)), save_fingerprint=bool(config.get('saveFingerprint')))
        except SessionStopped:
            _release_temp_inbox(account)
            return {'state': 'stopped', 'index': index}
        except Exception as error:
            emit('error', 'GENERATOR', f'Could not save token file: {error}')
        if saved_to_file:
            emit('success', 'GENERATOR', 'Token line appended to output file')
        print(json.dumps({'type': 'task_complete', 'index': task_number, 'total': event_total, 'account': public_account_payload(account), 'savedToFile': saved_to_file, 'outputLine': output_line}), flush=True)
        _release_temp_inbox(account)
        return {'state': 'complete', 'index': index}

    def _finish_stopped():
        emit('warning', 'GENERATOR', 'Generation stopped by user.')
        print(json.dumps({'type': 'done', 'success': False, 'message': 'Stopped by user'}), flush=True)
        return 0

    if generate_infinite:
        if thread_count == 1:
            index = 0
            while not should_stop():
                result = run_task(index)
                if result['state'] == 'stopped':
                    return _finish_stopped()
                index += 1
                if wait_enabled and not should_stop():
                    emit('waiting', 'GENERATOR', f'Waiting {wait_time}s before next task…')
                    time.sleep(wait_time)
            return _finish_stopped()
        stopped = False
        index = 0
        with ThreadPoolExecutor(max_workers=thread_count) as executor:
            pending = set()
            while not stopped:
                while len(pending) < thread_count and not should_stop():
                    pending.add(executor.submit(run_task, index))
                    index += 1
                if should_stop():
                    stopped = True
                if not pending:
                    break
                done, pending = wait(pending, timeout=1.0, return_when=FIRST_COMPLETED)
                for future in done:
                    try:
                        try:
                            result = future.result()
                        except Exception as error:
                            emit('error', 'GENERATOR', str(error))
                            continue
                    finally:
                        pass
                    if result.get('state') == 'stopped':
                        stopped = True
        if stopped or should_stop():
            return _finish_stopped()
    elif thread_count == 1:
        for index in range(token_count):
            if should_stop():
                emit('warning', 'GENERATOR', 'Generation stopped by user.')
                print(json.dumps({'type': 'done', 'success': False, 'message': 'Stopped by user'}), flush=True)
                return 0
            result = run_task(index)
            if result['state'] == 'stopped':
                emit('warning', 'GENERATOR', 'Generation stopped by user.')
                print(json.dumps({'type': 'done', 'success': False, 'message': 'Stopped by user'}), flush=True)
                return 0
            if not wait_enabled:
                continue
            if not index < token_count - 1:
                continue
            if should_stop():
                continue
            emit('waiting', 'GENERATOR', f'Waiting {wait_time}s before next task…')
            time.sleep(wait_time)
    else:
        stopped = False
        with ThreadPoolExecutor(max_workers=thread_count) as executor:
            futures = [executor.submit(run_task, index) for index in range(token_count)]
            for future in as_completed(futures):
                if should_stop():
                    stopped = True
                try:
                    result = future.result()
                except Exception as error:
                    emit('error', 'GENERATOR', str(error))
                    continue
                if result.get('state') == 'stopped':
                    stopped = True
            if stopped:
                emit('warning', 'GENERATOR', 'Generation stopped by user.')
                print(json.dumps({'type': 'done', 'success': False, 'message': 'Stopped by user'}), flush=True)
                return 0
    emit('success', 'GENERATOR', 'Generation session finished.')
    print(json.dumps({'type': 'done', 'success': True}), flush=True)
    return 0

def cmd_token_resolver(config):
    clear_stop()
    install_stop_handlers()
    accounts = config.get('resolverAccounts') or []
    browser_name = config.get('browser', 'Brave')
    python_cmd = ensure_managed_python(emit)
    if not python_cmd:
        message = 'LUNA Python environment is not ready. Open Token Gen Settings → Repair setup. On Mac, use Python 3.11ΓÇô3.12 from python.org (not 3.14).'
        emit('error', 'RESOLVER', message)
        print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
        return 1
    if not package_ready(python_cmd):
        emit('info', 'LUNADRIVER', 'LUNADriver missing in the LUNA environment. Installing now…')
        if not (ensure_automation_packages(python_cmd, emit) and package_ready(python_cmd)):
            message = 'LUNADriver is not installed. Click Setup LUNADriver in Token Gen Settings.'
            emit('error', 'RESOLVER', message)
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
    if not accounts:
        message = 'No accounts to resolve. Import email:pass:token lines first.'
        emit('error', 'RESOLVER', message)
        print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
        return 1
    os.environ['LUNA_CAPTCHA_PROVIDER'] = 'NoneCap'
    captcha_key = os.environ.get('LUNA_NONECAP_API_KEY', '').strip()
    if not captcha_key:
        message = 'Token Resolver requires a NoneCap API key. Add it under Token Gen Settings → Captcha (NoneCap is enabled automatically for resolver login).'
        emit('error', 'RESOLVER', message)
        print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
        return 1
    emit('info', 'CAPTCHA', 'NoneCap extension will load for Discord login (Token Resolver)')
    from token_resolver import run_resolver_batch
    try:
        return run_resolver_batch(accounts, browser_name=browser_name, captcha_solver_enabled=True)
    except Exception as error:
        message = str(error)
        emit('error', 'RESOLVER', message)
        print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
        return 1

def cmd_token_login(config):
    clear_stop()
    browser_name = config.get('browser', 'Brave')
    token = config.get('token', '')
    username = config.get('username', '')
    try:
        run_token_login(token=token, browser_name=browser_name, username=username)
        return 0
    except Exception as error:
        emit('error', 'VIEWER', str(error))
        print(json.dumps({'type': 'viewer_closed', 'success': False, 'message': str(error)}), flush=True)
        print(json.dumps({'type': 'done', 'success': False, 'viewer': True, 'message': str(error)}), flush=True)
        return 1

def cmd_stop_token_viewer():
    request_viewer_stop()
    print(json.dumps({'type': 'viewer_closed', 'success': True, 'message': 'Stopping viewer'}), flush=True)
    return 0

def cmd_proxy_trust(config):
    from proxy_trust_check import run_proxy_trust_from_config
    emit('info', 'PROXY', 'Running HTTP proxy trust check (first proxy line)…')
    try:
        result = run_proxy_trust_from_config(config)
    except Exception as error:
        message = str(error)
        emit('error', 'PROXY', message)
        print(json.dumps({'type': 'proxy_trust', 'success': False, 'message': message}), flush=True)
        print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
        return 1
    emit('success', 'PROXY', f'Trust score {result.get('trust_score')}/100 ({result.get('verdict')}) — exit IP {result.get('exit_ip')}')
    print(json.dumps({'type': 'proxy_trust', **result}), flush=True)
    print(json.dumps({'type': 'done', 'success': True}), flush=True)
    return 0

def main():
    if len(sys.argv) < 2:
        print(json.dumps({'type': 'error', 'message': 'Missing command'}), flush=True)
        return 1
    command = sys.argv[1]
    if command in ('status', 'setup', 'fetch', 'register', 'token-login', 'token-resolver', 'stop-token-viewer', 'proxy-trust'):
        if not ensure_runner_interpreter(emit):
            message = 'LUNA Python environment is not ready. Open Token Gen Settings → Repair setup (or Setup LUNADriver).'
            emit('error', 'LUNADRIVER', message)
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
        if command != 'stop-token-viewer' and not verify_runtime_gate(emit):
            message = 'Automation is not authorized. Log in through LUNA Token Gen.'
            print(json.dumps({'type': 'done', 'success': False, 'message': message}), flush=True)
            return 1
    if command == 'status':
        return cmd_status()
    if command == 'setup':
        return cmd_setup(load_runner_config())
    if command == 'fetch':
        return cmd_setup(load_runner_config())
    if command == 'register':
        return cmd_register(load_runner_config())
    if command == 'token-login':
        return cmd_token_login(load_runner_config())
    if command == 'token-resolver':
        return cmd_token_resolver(load_runner_config())
    if command == 'stop-token-viewer':
        return cmd_stop_token_viewer()
    if command == 'proxy-trust':
        return cmd_proxy_trust(load_runner_config())
    print(json.dumps({'type': 'error', 'message': f'Unknown command: {command}'}), flush=True)
    return 1

if __name__ == '__main__':
    raise SystemExit(main())
# WARNING: Decompyle incomplete
