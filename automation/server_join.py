'''Join Discord servers via the client UI (Add Server → Join a Server).'''

from __future__ import annotations
import pathlib
import random
import re
from session_control import should_stop

def emit(level, source, message):
    import json
    print(json.dumps({'type': 'log', 'level': level, 'source': source, 'message': message}), flush=True)

def _check_stop():
    if should_stop():
        from discord_register import SessionStopped
        raise SessionStopped('Stopped by user')

async def _sleep(seconds):
    from discord_register import _sleep as discord_sleep
    await discord_sleep(seconds)

async def evaluate_js(page, script):
    from discord_register import evaluate_js as run_js
    return await run_js(page, script)

async def safe_click(element, description):
    from discord_register import safe_click as click
    await click(element, description)

def normalize_invite_line(raw: 'str') -> 'str':
    line = str(raw or '').strip()
    if not line or line.startswith('#'):
        return ''
    if line.startswith('<') and line.endswith('>'):
        line = line[1:-1].strip()
    code_match = re.search('(?:https?://)?(?:www\\.)?(?:discord\\.gg|discord(?:app)?\\.com/invite)/([A-Za-z0-9-]+)', line, re.I)
    if code_match:
        return f'https://discord.gg/{code_match.group(1)}'
    if re.fullmatch('[A-Za-z0-9-]{2,32}', line):
        return f'https://discord.gg/{line}'
    raise RuntimeError(f'Not a Discord invite link or code: {line[:80]}')

def invite_code_from_url(invite_url: 'str') -> 'str':
    url = str(invite_url or '').strip()
    match = re.search('(?:discord\\.gg/|invite/)([A-Za-z0-9-]+)', url, re.I)
    if match:
        return match.group(1)
    if re.fullmatch('[A-Za-z0-9-]{2,32}', url):
        return url
    return url

def load_server_invites_from_file(path: 'str') -> 'list[str]':
    file_path = pathlib.Path(str(path or '').strip())
    if not file_path.is_file():
        raise RuntimeError(f'Server invites file not found: {file_path}')
    invites = []
    for raw_line in file_path.read_text(encoding='utf-8', errors='replace').splitlines():
        normalized = normalize_invite_line(raw_line)
        if normalized:
            invites.append(normalized)
    if not invites:
        raise RuntimeError('Server invites file has no valid invite links (one per line).')
    return invites

def pick_server_invite_for_task(invites: 'list[str]', task_index: 'int') -> 'str':
    if not invites:
        return ''
    index = max(0, int(task_index) - 1)
    return invites[index % len(invites)]

async def dismiss_create_first_server_modal(page) -> 'str':
    """
    Close 'Create Your First Discord Server' after email verify.
    Returns 'join_link' if 'Have an invite already? Join a server' was clicked, else 'dismissed' or ''.
    """

    from phone_verify import click_by_text
    showing = await evaluate_js(page, "\n        (() => {\n          const text = ((document.body && document.body.innerText) || '').toLowerCase();\n          return text.includes('create your first discord server')\n            || text.includes('create your first server')\n            || text.includes('your server is where you and your friends hang out');\n        })()\n        ")
    if not showing:
        return ''
    emit('info', 'JOIN', 'Closing Create Your First Discord Server welcome modal')
    for label in ('Have an invite already?', 'Join a server', 'Have an invite already? Join a server'):
        if not await click_by_text(page, label, timeout=4):
            continue
        await _sleep(0.8)
        return 'join_link'
    closed = await evaluate_js(page, '\n        (() => {\n          const dialogs = [...document.querySelectorAll(\'[role="dialog"]\')];\n          for (const dialog of dialogs) {\n            const text = (dialog.innerText || \'\').toLowerCase();\n            if (!text.includes(\'create your first discord server\') && !text.includes(\'create your first server\')) {\n              continue;\n            }\n            const close = dialog.querySelector(\n              \'button[aria-label="Close"], [aria-label="Close"], button[class*="close"]\'\n            );\n            if (close) {\n              close.click();\n              return true;\n            }\n          }\n          const close = document.querySelector(\'[aria-label="Close"], [aria-label="close"]\');\n          if (close) {\n            close.click();\n            return true;\n          }\n          return false;\n        })()\n        ')
    if closed:
        await _sleep(0.6)
        return 'dismissed'
    from truedriver.core.keys import SpecialKeys
    try:
        await page.send_keys(SpecialKeys.ESCAPE)
    except Exception:
        pass
    await _sleep(0.4)
    return 'dismissed'

async def dismiss_post_verify_modals(page, attempts: 'int'=4):
    for _ in range(attempts):
        _check_stop()
        await dismiss_create_first_server_modal(page)
        from discord_register import evaluate_js_bounded, _DISMISS_ONBOARDING_SCRIPT
        await evaluate_js_bounded(page, _DISMISS_ONBOARDING_SCRIPT, timeout=8)
        await _sleep(0.8)

async def ensure_discord_client_ready(page):
    from browser_stealth import reduce_chrome_ui_noise
    from discord_register import _safe_page_get, evaluate_js_bounded
    current = str(await evaluate_js_bounded(page, 'location.href', timeout=8) or '')
    if 'discord.com/channels' not in current.lower():
        emit('info', 'JOIN', 'Opening discord.com/channels/@me')
        await _safe_page_get(page, 'https://discord.com/channels/@me', timeout=60)
        await _sleep(3)
    await reduce_chrome_ui_noise(page)
    await dismiss_post_verify_modals(page)
    await _sleep(1.0)

async def _join_invite_modal_visible(page) -> 'bool':
    element = await _find_join_invite_input(page)
    return element is not None

async def _find_join_invite_input(page):
    try:
        inputs = await page.query_selector_all('input')
    except Exception:
        inputs = []
    best = None
    best_score = -1
    for element in inputs or []:
        try:
            visible = await element.apply('(el) => !!(el.offsetParent || el.getClientRects().length)')
        except Exception:
            continue
        if visible:
            try:
                meta = await element.apply('(el) => ({ ph: (el.placeholder || \'\').toLowerCase(), aria: (el.getAttribute(\'aria-label\') || \'\').toLowerCase(), name: (el.name || \'\').toLowerCase(), inJoinDialog: !!(el.closest(\'[role="dialog"]\') &&  (el.closest(\'[role="dialog"]\').innerText || \'\').toLowerCase().includes(\'join a server\'))})', await_promise=False)
            except Exception:
                continue
            if isinstance(meta, dict):
                score = 0
                if meta.get('inJoinDialog'):
                    score += 20
                ph = str(meta.get('ph') or '')
                aria = str(meta.get('aria') or '')
                if 'invite' in ph or 'discord.gg' in ph or 'invite' in aria:
                    score += 15
                if 'link' in ph or 'link' in aria:
                    score += 8
                if score > best_score:
                    best_score = score
                    best = element
    if best_score > 0:
        return best

async def _click_add_server(page) -> 'bool':
    from phone_verify import click_by_text
    for label in ('Add a Server', 'Add a server', 'Create or join a server'):
        if not await click_by_text(page, label, timeout=8):
            continue
        await _sleep(0.8)
        return True
    clicked = await evaluate_js(page, '\n        (() => {\n          const isVisible = (el) => {\n            if (!el) return false;\n            const r = el.getBoundingClientRect();\n            return r.width > 6 && r.height > 6;\n          };\n          const labels = [\'add a server\', \'create or join a server\'];\n          const nodes = [...document.querySelectorAll(\'button,[role="button"],div[role="button"]\')];\n          for (const el of nodes) {\n            if (!isVisible(el)) continue;\n            const aria = (el.getAttribute(\'aria-label\') || \'\').trim().toLowerCase();\n            const text = (el.innerText || el.textContent || \'\').trim().toLowerCase();\n            if (labels.some((l) => aria.includes(l) || text === l)) {\n              el.click();\n              return true;\n            }\n          }\n          return false;\n        })()\n        ')
    return bool(clicked)

async def _open_join_server_dialog(page) -> 'bool':
    from phone_verify import click_by_text
    for label in ('Join a Server', 'Join a server', 'Have an invite already?', 'Have an invite already? Join a server'):
        if not await click_by_text(page, label, timeout=10):
            continue
        await _sleep(0.7)
        return True
    return False

async def _clear_and_type_invite(element, text: 'str') -> 'None':
    from phone_verify import focus_input
    from truedriver.core.keys import SpecialKeys
    await focus_input(element)
    await _sleep(0.25)
    for _ in range(2):
        try:
            await element.send_keys(SpecialKeys.CONTROL, 'a')
            await _sleep(0.08)
            await element.send_keys(SpecialKeys.BACKSPACE)
            await _sleep(0.1)
        except Exception:
            continue
    await _sleep(0.15)
    for char in str(text):
        await element.send_keys(char)
        await _sleep(random.uniform(0.04, 0.09))
    await _sleep(0.35)

async def _invite_validation_error_visible(page) -> 'bool':
    result = await evaluate_js(page, "\n        (() => {\n          const text = ((document.body && document.body.innerText) || '').toLowerCase();\n          return text.includes('please enter a valid invite')\n            || text.includes('valid invite link')\n            || text.includes('valid invite code');\n        })()\n        ")
    return bool(result)

async def _read_invite_input_value(page) -> 'str':
    element = await _find_join_invite_input(page)
    if not element:
        return ''
    try:
        return str(await element.apply("(el) => el.value || ''", await_promise=False) or '').strip()
    except Exception:
        return ''

async def _fill_invite_input(page, invite_url: 'str') -> 'bool':
    invite_url = str(invite_url or '').strip()
    if not invite_url:
        return False
    element = await _find_join_invite_input(page)
    if not element:
        return False
    code = invite_code_from_url(invite_url)
    candidates = []
    for value in code, invite_url, f'https://discord.gg/{code}':
        if not value:
            continue
        if value not in candidates:
            candidates.append(value)
    for attempt, value in enumerate(candidates, start=1):
        emit('info', 'JOIN', f'Typing invite ({attempt}/{len(candidates)}): {value}')
        await _clear_and_type_invite(element, value)
        await _sleep(0.6)
        if not await _invite_validation_error_visible(page):
            typed = await _read_invite_input_value(page)
            if typed:
                if code in typed or len(typed) >= len(code):
                    emit('success', 'JOIN', 'Discord accepted the invite input')
                    return True
        await _sleep(0.4)
    return not await _invite_validation_error_visible(page)

async def _confirm_join_server(page) -> 'bool':
    from phone_verify import click_by_text
    if await _invite_validation_error_visible(page):
        return False
    for label in ('Join Server', 'Join server'):
        if not await click_by_text(page, label, timeout=12):
            continue
        await _sleep(1.2)
        return True
    if await click_by_text(page, 'Join', timeout=6):
        await _sleep(1.2)
        return True
    return False

async def _dismiss_transient_modals(page):
    from truedriver.core.keys import SpecialKeys
    await dismiss_create_first_server_modal(page)
    for _ in range(2):
        try:
            await page.send_keys(SpecialKeys.ESCAPE)
        except Exception:
            pass
        await _sleep(0.2)

async def join_discord_server_via_ui(page, invite_url: 'str', *, phase: 'str'=''):
    """Use Discord's Add Server (+) → Join a Server flow."""

    invite_url = str(invite_url or '').strip()
    if not invite_url:
        return False
    tag = f' ({phase})' if phase else ''
    emit('info', 'JOIN', f'Joining server via invite{tag}')
    await ensure_discord_client_ready(page)
    opened_from_welcome = False
    welcome_action = await dismiss_create_first_server_modal(page)
    if welcome_action == 'join_link':
        opened_from_welcome = True
        await _sleep(0.8)
    if not await _join_invite_modal_visible(page) and not opened_from_welcome:
        if not await _click_add_server(page):
            raise RuntimeError("Could not find Discord's Add a Server (+) button.")
        await _sleep(0.6)
        if not await _open_join_server_dialog(page):
            raise RuntimeError('Could not open "Join a Server" in the Add Server dialog.')
        await _sleep(0.5)
    if not await _join_invite_modal_visible(page):
        raise RuntimeError('Join a Server dialog did not open.')
    if not await _fill_invite_input(page, invite_url):
        raise RuntimeError('Discord rejected the invite text — check the invite code in your .txt file is still valid.')
    await _sleep(0.5)
    if not await _confirm_join_server(page):
        raise RuntimeError('Could not click Join on the server invite dialog.')
    await _sleep(2.5)
    emit('success', 'JOIN', f'Server join submitted{tag}')
    return True

async def join_discord_server_pre_phone(page, invite_url: 'str'):
    try:
        return await join_discord_server_via_ui(page, invite_url, phase='before phone verify')
    except Exception as error:
        emit('warning', 'JOIN', f'Pre-phone server join did not finish ({error}). Continuing — phone verify may still appear.')
        return False

async def join_discord_server_post_phone(page, invite_url: 'str'):
    await _dismiss_transient_modals(page)
    await _sleep(0.8)
    try:
        return await join_discord_server_via_ui(page, invite_url, phase='after phone verify')
    except Exception as error:
        emit('warning', 'JOIN', f'Post-phone server join failed: {error}')
        return False

