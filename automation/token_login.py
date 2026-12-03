import asyncio
import json
from session_control import (clear_viewer_stop, install_viewer_stop_handlers, should_viewer_stop)

def emit(level, source, message):
    print(json.dumps({'type': 'log', 'level': level, 'source': source, 'message': message}), flush=True)

async def _sleep(seconds):
    end = __import__('time').monotonic() + seconds
    while __import__('time').monotonic() < end:
        if should_viewer_stop():
            return
        await asyncio.sleep(min(0.35, end - __import__('time').monotonic()))

async def inject_discord_token(page, token):
    from discord_register import evaluate_js
    token_json = json.dumps(token)
    script = f'\n    (function() {{\n      const token = {token_json};\n      const login = (value) => {{\n        const timer = setInterval(() => {{\n          const iframe = document.createElement("iframe");\n          document.body.appendChild(iframe);\n      iframe.contentWindow.localStorage.token = `"${{value}}"`;\n        }}, 50);\n        setTimeout(() => {{\n          clearInterval(timer);\n          location.reload();\n        }}, 2500);\n      }};\n      login(token);\n      return true;\n    }})()\n    '
    await evaluate_js(page, script)

async def run_token_login_async(token, browser_name='Brave', username=''):
    from discord_register import wait_for_selector
    from luna_runtime import find_browser_executable
    token = str(token or '').strip().strip('"')
    if not token or token == '—':
        raise RuntimeError('This account does not have a usable token.')
    clear_viewer_stop()
    install_viewer_stop_handlers()
    engine = 'Brave' if browser_name == 'Brave' else 'Chromium'
    executable = find_browser_executable(engine)
    if not executable:
        label = 'Brave' if engine == 'Brave' else 'Chrome'
        raise RuntimeError(f'{label} was not found. Install the browser and try again.')
    label = 'Brave' if engine == 'Brave' else 'Chrome'
    emit('info', 'VIEWER', f'Opening {label} for token login')
    emit('info', 'VIEWER', f'Account: {username or 'unknown'}')
    from browser_stealth import (apply_page_stealth, enrich_truedriver_start_kwargs, prime_browser_locale, start_truedriver_browser, stealth_log_line)
    start_kwargs = {'headless': False, 'browser_executable_path': executable}
    stealth_profile = enrich_truedriver_start_kwargs(start_kwargs, executable)
    if stealth_profile:
        emit('info', 'STEALTH', stealth_log_line())
    browser = await start_truedriver_browser(start_kwargs, emit=emit, log_source='VIEWER')
    try:
        await prime_browser_locale(browser, stealth_profile)
        page = await browser.get('https://discord.com/login')
        await apply_page_stealth(page, stealth_profile)
        emit('info', 'VIEWER', 'Waiting for Discord login page')
        await wait_for_selector(page, ['input[name="email"]', 'input[name="password"]', 'form'], timeout=90, step_name='Discord login page')
        await _sleep(1)
        emit('info', 'VIEWER', 'Injecting token and reloading Discord')
        await inject_discord_token(page, token)
        await _sleep(6)
        print(json.dumps({'type': 'viewer_ready', 'username': username or '', 'message': 'Token login browser is open.'}), flush=True)
        emit('success', 'VIEWER', 'Logged in — browser stays open until you click End browser')
        while not should_viewer_stop():
            await asyncio.sleep(0.4)
        emit('info', 'VIEWER', 'Closing token viewer browser')
    finally:
        try:
            await browser.stop()
        except Exception:
            pass
        print(json.dumps({'type': 'viewer_closed', 'success': True}), flush=True)
        print(json.dumps({'type': 'done', 'success': True, 'viewer': True}), flush=True)

def run_token_login(token, browser_name='Brave', username=''):
    return asyncio.run(run_token_login_async(token, browser_name=browser_name, username=username))

