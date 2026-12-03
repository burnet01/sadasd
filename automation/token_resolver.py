'''Re-login burnt Discord tokens via Rambler mail + new-location IP verification.'''

from __future__ import annotations
import asyncio
import json
import secrets
import shutil
import string
import tempfile
import time
from session_control import should_stop

class DiscordPasswordResetRequired(RuntimeError):
    '''Discord blocked login until the account password is reset.'''

from discord_register import (SessionStopped, _check_stop, _fill_input, _safe_page_get, _sleep, click_page_point, close_open_dropdown, emit, evaluate_js, safe_click, wait_for_selector)

def parse_resolver_line(line: 'str') -> 'dict | None':
    text = str(line or '').strip()
    if not text or text.startswith('#'):
        return
    parts = text.split(':')
    if len(parts) < 3:
        return
    email = parts[0].strip()
    password = parts[1].strip()
    token = ':'.join(parts[2:]).strip()
    if not email or not password or not token:
        return
    return {'email': email, 'password': password, 'token': token}

RAMBLER_MAIL_HOME = 'https://mail.rambler.ru/'
RAMBLER_INBOX_URL = 'https://mail.rambler.ru/folder/INBOX/'
RAMBLER_EMBED_LOGIN_URL = 'https://id.rambler.ru/login-20/login?back=https%3A%2F%2Fmail.rambler.ru%2F&rname=mail&theme=mail&session=false&param=embed&iframeOrigin=https%3A%2F%2Fmail.rambler.ru'
_RAMBLER_AUTH_DISABLED_PHRASES = ('╨░╨▓╤é╨╛╤Ç╨╕╨╖╨░╤å╨╕╤Å ╨┐╤Ç╨╛╨╡╨║╤é╨░', '╨╛╤é╨║╨╗╤Ä╤ç╨╡╨╜╨░', '╨▓╤à╨╛╨┤ ╤ç╨╡╤Ç╨╡╨╖ rambler id', '╨╜╨╡╨┤╨╛╤ü╤é╤â╨┐╨╡╨╜', 'project authorization', 'authorization is disabled', 'rambler id is not available', 'not available on this site')
_RAMBLER_LOGIN_SELECTORS = ('#login', 'input[name="login"]', 'input#login', 'input[type="email"]', 'input[type="text"]', 'input[inputmode="email"]', 'input[autocomplete="username"]', 'input[autocomplete="email"]')
_RAMBLER_FORM_PROBE_JS = "\n(() => {\n  function visible(el) {\n    if (!el || el.disabled) return false;\n    const ty = (el.type || '').toLowerCase();\n    if (ty === 'hidden') return false;\n    const r = el.getBoundingClientRect();\n    return r.width > 12 && r.height > 12;\n  }\n  const inputs = [...document.querySelectorAll('input')].filter(visible);\n  const hasPass = inputs.some((i) => (i.type || '').toLowerCase() === 'password');\n  const hasLogin = inputs.some((i) => {\n    const ty = (i.type || '').toLowerCase();\n    return ty !== 'password' && ty !== 'checkbox' && ty !== 'submit';\n  });\n  return hasPass && hasLogin;\n})()\n"
_RAMBLER_PASSWORD_SELECTORS = ('#password', 'input[name="password"]', 'input#password', 'input[type="password"]', 'input[autocomplete="current-password"]')
_SET_INPUT_VALUE_JS = "\n(function(target, value) {\n  function setNative(el, val) {\n    if (!el) return false;\n    const proto = el.tagName === 'TEXTAREA'\n      ? HTMLTextAreaElement.prototype\n      : HTMLInputElement.prototype;\n    const desc = Object.getOwnPropertyDescriptor(proto, 'value');\n    if (desc && desc.set) desc.set.call(el, val);\n    else el.value = val;\n    el.dispatchEvent(new Event('input', { bubbles: true }));\n    el.dispatchEvent(new Event('change', { bubbles: true }));\n    return true;\n  }\n  if (typeof target === 'string') {\n    for (const sel of target.split(',')) {\n      const el = document.querySelector(sel.trim());\n      if (el && setNative(el, value)) return true;\n    }\n    return false;\n  }\n  return setNative(target, value);\n})\n"

async def _page_text_contains(page, *needles: 'str') -> 'bool':
    script = "(() => { const t = ((document.body && document.body.innerText) || '').toLowerCase(); return " + ' && '.join((f't.includes({json.dumps(n.lower())})' for n in needles)) + '; })()'
    return bool(await evaluate_js(page, script))

async def _rambler_contexts(page):
    '''Page plus child frames (Rambler embeds id.rambler.ru in an iframe).'''

    contexts = [page]
    try:
        await page.switch_to_main_frame()
    except Exception:
        pass
    try:
        frames = await page.get_frames()
        if frames:
            for frame in frames:
                if frame is page:
                    continue
                if frame not in contexts:
                    contexts.append(frame)
    except Exception:
        pass
    return contexts

async def _rambler_body_text(page) -> 'str':
    parts = []
    for ctx in await _rambler_contexts(page):
        chunk = str(await evaluate_js(ctx, "document.body ? document.body.innerText : ''") or '')
        if chunk:
            parts.append(chunk)
    return '\n'.join(parts)

async def _rambler_auth_disabled(page) -> 'bool':
    body = (await _rambler_body_text(page)).lower()
    if not body.strip():
        return False
    return any((phrase in body for phrase in _RAMBLER_AUTH_DISABLED_PHRASES))

async def _evaluate_first_rambler_context(page, script):
    for ctx in await _rambler_contexts(page):
        try:
            if hasattr(ctx, 'evaluate'):
                result = await evaluate_js(ctx, script)
                if isinstance(result, dict):
                    if result.get('ok') is False:
                        continue
                    if result.get('ok'):
                        return result, ctx
                    continue
                if result:
                    return result, ctx
        except Exception:
            continue
    return (None, None)

def _rambler_fill_submit_script(email: 'str', password: 'str') -> 'str':
    email_json = json.dumps(email)
    password_json = json.dumps(password)
    return f'\n(() => {{\n  function visible(el) {{\n    if (!el || el.disabled) return false;\n    const ty = (el.type || \'\').toLowerCase();\n    if (ty === \'hidden\') return false;\n    const r = el.getBoundingClientRect();\n    return r.width > 12 && r.height > 12;\n  }}\n  function setNative(el, val) {{\n    const proto = el.tagName === \'TEXTAREA\'\n      ? HTMLTextAreaElement.prototype\n      : HTMLInputElement.prototype;\n    const desc = Object.getOwnPropertyDescriptor(proto, \'value\');\n    if (desc && desc.set) desc.set.call(el, val);\n    else el.value = val;\n    el.dispatchEvent(new Event(\'input\', {{ bubbles: true }}));\n    el.dispatchEvent(new Event(\'change\', {{ bubbles: true }}));\n    return true;\n  }}\n  const inputs = [...document.querySelectorAll(\'input\')].filter(visible);\n  const passEl = inputs.find((i) => (i.type || \'\').toLowerCase() === \'password\');\n  let loginEl = inputs.find((i) => {{\n    const ph = (i.placeholder || \'\').toLowerCase();\n    const nm = (i.name || \'\').toLowerCase();\n    const ty = (i.type || \'\').toLowerCase();\n    if (ty === \'password\' || ty === \'checkbox\' || ty === \'hidden\' || ty === \'submit\') return false;\n    return ph.includes(\'╨┐╨╛╤ç╤é\') || ph.includes(\'╨┐╨╛╤ç╤é╨░\') || ph.includes(\'mail\')\n      || nm.includes(\'login\') || nm.includes(\'email\') || i.id === \'login\' || ty === \'email\';\n  }});\n  if (!loginEl) {{\n    loginEl = inputs.find((i) => {{\n      const ty = (i.type || \'\').toLowerCase();\n      return ty === \'text\' || ty === \'email\';\n    }});\n  }}\n  if (!loginEl || !passEl) return {{ ok: false, reason: \'missing_fields\' }};\n  setNative(loginEl, {email_json});\n  setNative(passEl, {password_json});\n  for (const btn of document.querySelectorAll(\'button, [role="button"], input[type="submit"]\')) {{\n    const text = (btn.innerText || btn.value || btn.textContent || \'\').replace(/\\s+/g, \' \').trim().toLowerCase();\n    if (text === \'╨▓╨╛╨╣╤é╨╕\' || (text.includes(\'╨▓╨╛╨╣╤é╨╕\') && !text.includes(\'╤ü╨▒╨╡╤Ç\'))) {{\n      btn.click();\n      return {{ ok: true, reason: \'clicked_voiti\' }};\n    }}\n  }}\n  try {{\n    const form = passEl.closest(\'form\');\n    if (form) {{\n      form.requestSubmit();\n      return {{ ok: true, reason: \'form_submit\' }};\n    }}\n  }} catch (e) {{}}\n  passEl.dispatchEvent(new KeyboardEvent(\'keydown\', {{ key: \'Enter\', code: \'Enter\', bubbles: true }}));\n  return {{ ok: true, reason: \'enter_key\' }};\n}})()\n'

async def _open_rambler_mail_login_surface(browser, page, stealth_profile):
    '''Navigate the Rambler tab in place — never browser.get() (that focuses the wrong tab).'''

    from browser_stealth import apply_page_stealth
    if page is None:
        page = await browser.get(RAMBLER_MAIL_HOME, timeout=90, new_tab=True)
        await apply_page_stealth(page, stealth_profile)
        await _sleep(3.0)
        return page
    href = str(await evaluate_js(page, "location.href || ''") or '').lower()
    if 'mail.rambler.ru' in href or 'id.rambler.ru' in href:
        emit('info', 'RESOLVER', 'Using existing Rambler browser tab')
        return page
    emit('info', 'RESOLVER', 'Loading mail.rambler.ru on the Rambler tab')
    await _safe_page_get(page, RAMBLER_MAIL_HOME, timeout=90)
    await apply_page_stealth(page, stealth_profile)
    await _sleep(3.5)
    if await _rambler_auth_disabled(page):
        emit('warning', 'RESOLVER', 'Rambler blocked bare login — retrying embed mail login URL')
        await _safe_page_get(page, RAMBLER_EMBED_LOGIN_URL, timeout=90)
        await apply_page_stealth(page, stealth_profile)
        await _sleep(2.5)
    if await _rambler_auth_disabled(page):
        raise RuntimeError('Rambler mail login is unavailable (project authorization disabled). Try again in a few minutes or sign in to mail.rambler.ru manually once, then rerun resolver.')
    return page

async def _rambler_perform_login(page, email: 'str', password: 'str') -> 'bool':
    script = _rambler_fill_submit_script(email, password)
    for _attempt in range(8):
        _check_stop()
        result, _ctx = await _evaluate_first_rambler_context(page, script)
        if isinstance(result, dict) and result.get('ok'):
            emit('info', 'RESOLVER', f'Submitted Rambler login (╨ƒ╨╛╤ç╤é╨░ / ╨ƒ╨░╤Ç╨╛╨╗╤î) via {result.get('reason', 'ok')}')
            return True
        ready, _ = await _evaluate_first_rambler_context(page, _RAMBLER_FORM_PROBE_JS)
        if not ready:
            await _sleep(0.6)
            continue
        emit('warning', 'RESOLVER', 'Rambler login fields visible but fill script did not complete — retrying')
        await _sleep(0.8)
    return False

async def _query_in_rambler_contexts(page, selector: 'str'):
    for ctx in await _rambler_contexts(page):
        try:
            element = await ctx.query_selector(selector)
        except Exception:
            element = None
        if element:
            return element, ctx
    return (None, None)

async def _wait_rambler_login_surface(page, timeout=75.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        ready, ctx = await _evaluate_first_rambler_context(page, _RAMBLER_FORM_PROBE_JS)
        if ready and ctx is not None:
            emit('info', 'RESOLVER', 'Rambler login form detected (╨Æ╤à╨╛╨┤ — ╨ƒ╨╛╤ç╤é╨░ / ╨ƒ╨░╤Ç╨╛╨╗╤î)')
            return ctx
        for selector in _RAMBLER_LOGIN_SELECTORS:
            element, hit = await _query_in_rambler_contexts(page, selector)
            if not element:
                continue
            return hit
        await _sleep(0.45)
    raise RuntimeError('Timed out waiting for Rambler login form at mail.rambler.ru/auth (╨ƒ╨╛╤ç╤é╨░ / ╨ƒ╨░╤Ç╨╛╨╗╤î fields).')

async def _fill_rambler_input(ctx, selectors: 'tuple[str, ...]', value: 'str', label: 'str') -> 'None':
    deadline = time.monotonic() + 45
    element = None
    hit_ctx = None
    while time.monotonic() < deadline:
        _check_stop()
        for selector in selectors:
            for search_page in await _rambler_contexts(ctx):
                try:
                    candidate = await search_page.query_selector(selector)
                except Exception:
                    candidate = None
                if not candidate:
                    continue
                element = candidate
                hit_ctx = search_page
                break
            if element:
                break
        if element:
            break
        await _sleep(0.35)
    if not element or not hit_ctx:
        raise RuntimeError(f'Could not find Rambler {label} field on login page.')
    emit('info', 'RESOLVER', f'Entering Rambler {label}')
    try:
        await safe_click(element, f'Rambler {label}')
    except Exception:
        pass
    try:
        await element.clear_input()
    except Exception:
        pass
    value_json = json.dumps(value)
    filled = False
    for selector in selectors:
        script = f'({_SET_INPUT_VALUE_JS})({json.dumps(selector)}, {value_json})'
        try:
            if await evaluate_js(hit_ctx, script):
                filled = True
                break
        except Exception:
            continue
    if not filled:
        try:
            await element.send_keys(value)
        except Exception as error:
            raise RuntimeError(f'Could not type Rambler {label}: {error}') from error

async def _click_button_with_text(page, labels: 'tuple[str, ...]') -> 'bool':
    labels_json = json.dumps([label.lower() for label in labels])
    script = f'\n    (() => {{\n      const want = {labels_json};\n      const nodes = [...document.querySelectorAll(\'button, a, [role="button"], input[type="submit"]\')];\n      for (const el of nodes) {{\n        const text = (el.innerText || el.value || el.getAttribute(\'aria-label\') || \'\').trim().toLowerCase();\n        if (!text) continue;\n        if (want.some((label) => text === label || text.includes(label))) {{\n          el.click();\n          return true;\n        }}\n      }}\n      return false;\n    }})()\n    '
    return bool(await evaluate_js(page, script))

async def _submit_rambler_login(ctx) -> 'None':
    labels = ('╨▓╨╛╨╣╤é╨╕', '╨▓╤à╨╛╨┤', '╨┐╤Ç╨╛╨┤╨╛╨╗╨╢╨╕╤é╤î', '╨┤╨░╨╗╨╡╨╡', 'sign in', 'log in', 'login')
    for search_ctx in await _rambler_contexts(ctx):
        if await _click_button_with_text(search_ctx, labels):
            return
        submit = None
        try:
            submit = await search_ctx.query_selector('button[type="submit"]')
        except Exception:
            submit = None
        if not submit:
            continue
        await safe_click(submit, 'Rambler submit')
        return
    submit_js = '\n    (() => {\n      const words = /╨▓╨╛╨╣╤é╨╕|╨▓╤à╨╛╨┤|╨┐╤Ç╨╛╨┤╨╛╨╗╨╢╨╕╤é╤î|╨┤╨░╨╗╨╡╨╡|sign in|log in/i;\n      const form = document.querySelector(\'form\');\n      if (form) {\n        try { form.requestSubmit(); return true; } catch (e) {}\n      }\n      for (const btn of document.querySelectorAll(\'button, [role="button"], input[type="submit"]\')) {\n        const text = (btn.innerText || btn.value || btn.getAttribute(\'aria-label\') || \'\').trim();\n        if (words.test(text)) { btn.click(); return true; }\n      }\n      const pass = document.querySelector(\'#password, input[name="password"], input[type="password"]\');\n      if (pass) {\n        pass.dispatchEvent(new KeyboardEvent(\'keydown\', { key: \'Enter\', code: \'Enter\', bubbles: true }));\n        pass.dispatchEvent(new KeyboardEvent(\'keyup\', { key: \'Enter\', code: \'Enter\', bubbles: true }));\n        return true;\n      }\n      return false;\n    })()\n    '
    for search_ctx in await _rambler_contexts(ctx):
        if await evaluate_js(search_ctx, submit_js):
            return
    raise RuntimeError('Could not submit Rambler login form (Russian UI).')

async def _rambler_still_on_login(ctx) -> 'bool':
    href = str(await evaluate_js(ctx, "location.href || ''") or '').lower()
    if 'id.rambler.ru/login' in href:
        return True
    login_visible = False
    password_visible = False
    for search_ctx in await _rambler_contexts(ctx):
        try:
            if await search_ctx.query_selector(_RAMBLER_LOGIN_SELECTORS[0]):
                login_visible = True
            if await search_ctx.query_selector(_RAMBLER_PASSWORD_SELECTORS[0]):
                password_visible = True
        except Exception:
            continue
    return login_visible and password_visible

async def _rambler_inbox_visible(page) -> 'bool':
    href = str(await evaluate_js(page, "location.href || ''") or '').lower()
    if 'id.rambler.ru/login' in href or href.rstrip('/').endswith('/auth'):
        if await _rambler_still_on_login(page):
            return False
    if 'mail.rambler.ru' not in href:
        return False
    if '/folder/' in href or 'inbox' in href:
        return True
    body = str(await evaluate_js(page, "document.body ? document.body.innerText.slice(0, 800) : ''") or '').lower()
    if '╨▓╤à╨╛╨┤╤Å╤ë' in body or 'incoming' in body:
        return True
    if 'discord' in body:
        if 'verify' in body or 'verify discord' in body:
            return True
    return not await _rambler_still_on_login(page) and '/auth' not in href

async def _wait_rambler_mail_inbox(browser, page, stealth_profile, timeout=90.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        if await _rambler_inbox_visible(page):
            emit('info', 'RESOLVER', 'Rambler inbox ready on current tab')
            await _sleep(1.5)
            return page
        if not await _rambler_still_on_login(page):
            break
        await _sleep(1.0)
    emit('info', 'RESOLVER', 'Opening Rambler inbox on the same tab (╨Æ╤à╨╛╨┤╤Å╤ë╨╕╨╡)')
    from browser_stealth import apply_page_stealth
    await _safe_page_get(page, RAMBLER_INBOX_URL, timeout=90)
    await apply_page_stealth(page, stealth_profile)
    await _sleep(3.0)
    return page

async def _discord_new_location_detected(page) -> 'bool':
    script = "\n    (() => {\n      const t = ((document.body && document.body.innerText) || '').toLowerCase();\n      return t.includes('new login location') || t.includes('check your e-mail')\n        || t.includes('check your email') || t.includes('verify discord login');\n    })()\n    "
    return bool(await evaluate_js(page, script))

_PASSWORD_RESET_NEEDLES = ('please reset your password', 'reset your password to log in', 'reset your password before')

async def _discord_password_reset_required(page) -> 'bool':
    body = (await _tab_body_snippet(page, 900)).lower()
    if not body and page is not None:
        try:
            body = str(await evaluate_js(page, "document.body ? document.body.innerText.slice(0, 900) : ''") or '').lower()
        except Exception:
            body = ''
    return any((needle in body for needle in _PASSWORD_RESET_NEEDLES)) or 'reset your password' in body

def _raise_discord_password_reset(email: 'str'='') -> 'None':
    who = f' ({email})' if email else ''
    emit('warning', 'RESOLVER', f'Discord requires password reset{who} — cannot refresh token until password is changed.')
    raise DiscordPasswordResetRequired('Discord requires password reset — change the account password, update your import line, then run the resolver again.')

async def _check_discord_password_reset(page, *, email: 'str'='') -> 'None':
    if await _discord_password_reset_required(page):
        _raise_discord_password_reset(email)

def _generate_resolver_password() -> 'str':
    '''Discord-safe random password (meets typical 8+ mixed rules).'''

    lower = ''.join((secrets.choice(string.ascii_lowercase) for _ in range(6)))
    upper = secrets.choice(string.ascii_uppercase)
    digit = secrets.choice(string.digits)
    special = secrets.choice('!@#$%')
    extra = ''.join((secrets.choice(string.ascii_letters + string.digits) for _ in range(secrets.choice(range(2, 5)))))
    return f'Luna{upper}{lower}{digit}{special}{extra}'

async def _request_discord_password_reset(page, email: 'str', *, captcha_solver_enabled: 'bool') -> 'None':
    emit('info', 'RESOLVER', 'Requesting Discord password reset email…')
    await _activate_tab(page)
    href = (await _tab_url(page)).lower()
    if '/forgot' not in href:
        clicked = await _click_button_with_text(page, ('forgot', 'forgot your password', 'forgot password', 'reset password'))
        if not clicked:
            await _safe_page_get(page, 'https://discord.com/forgot', timeout=90)
    await wait_for_selector(page, ['input[name="email"]', 'input[type="email"]', 'input[autocomplete="username"]'], timeout=60, step_name='Discord forgot-password email')
    await _fill_input(page, 'input[name="email"]', email, 'email')
    await _sleep(0.35)
    if not await _click_button_with_text(page, ('reset', 'send', 'submit', 'continue', 'recover')):
        await _submit_discord_login(page)
    if captcha_solver_enabled:
        from discord_register import wait_for_captcha_cleared
        await wait_for_captcha_cleared(page, context='discord password reset', timeout=420)
    emit('info', 'RESOLVER', 'Password reset email requested — checking Rambler inbox')
    await _sleep(3.0)

_RAMBLER_PICK_RESET_MAIL_JS = '\n(() => {\n  function norm(s) {\n    return (s || \'\').replace(/\\s+/g, \' \').trim().toLowerCase();\n  }\n  function subjectScore(subject) {\n    const s = norm(subject);\n    if (!s.includes(\'discord\')) return -100;\n    if (s.includes(\'password reset\') || s.includes(\'reset your password\')) return 100;\n    if (s.includes(\'reset password\')) return 98;\n    if (s.includes(\'password\') && s.includes(\'reset\')) return 95;\n    if (s.includes(\'verify email address\')) return -100;\n    return -50;\n  }\n  function rowSubject(row) {\n    const raw = (row.innerText || row.textContent || \'\').trim();\n    const lines = raw.split(/\\n+/).map((line) => norm(line)).filter(Boolean);\n    for (const line of lines) {\n      if (line.includes(\'password\') && line.includes(\'discord\')) return line;\n      if (line.includes(\'reset\')) return line;\n    }\n    return lines[0] || norm(raw).slice(0, 160);\n  }\n  function collectInboxRows() {\n    const rows = [];\n    const seen = new Set();\n    for (const a of document.querySelectorAll(\'a[href*="INBOX"], a[href*="/folder/"]\')) {\n      const href = (a.getAttribute(\'href\') || \'\').toLowerCase();\n      if (!href.includes(\'inbox\')) continue;\n      if (seen.has(href)) continue;\n      const r = a.getBoundingClientRect();\n      if (r.width < 60 || r.height < 18 || r.height > 140) continue;\n      const text = norm(a.innerText || a.textContent);\n      if (text.length > 220) continue;\n      seen.add(href);\n      rows.push(a);\n    }\n    return rows;\n  }\n  const rows = collectInboxRows();\n  const ranked = [];\n  for (const row of rows) {\n    const subject = rowSubject(row);\n    const score = subjectScore(subject);\n    if (score < 90) continue;\n    const r = row.getBoundingClientRect();\n    ranked.push({\n      score,\n      y: r.top,\n      x: r.left + r.width / 2,\n      cy: r.top + r.height / 2,\n      subject,\n      row,\n    });\n  }\n  if (!ranked.length) return { ok: false, reason: \'no_reset_mail\' };\n  ranked.sort((a, b) => b.score - a.score || a.y - b.y);\n  const best = ranked[0];\n  best.row.scrollIntoView({ block: \'center\', behavior: \'instant\' });\n  try {\n    best.row.click();\n    return {\n      ok: true,\n      subject: best.subject,\n      x: best.x,\n      y: best.cy,\n    };\n  } catch (e) {\n    return { ok: false, reason: \'click_failed\' };\n  }\n})()\n'

async def _click_rambler_reset_message(page) -> 'bool':
    await _dismiss_rambler_overlays(page)
    for ctx in await _rambler_contexts(page):
        result = await evaluate_js(ctx, _RAMBLER_PICK_RESET_MAIL_JS)
        if not isinstance(result, dict):
            continue
        if not result.get('ok'):
            continue
        subj = str(result.get('subject') or 'Discord password reset')
        emit('info', 'RESOLVER', f'Opened reset email: {subj[:80]}')
        try:
            x = float(result.get('x') or 0)
            y = float(result.get('y') or 0)
            if x > 2 and y > 2:
                await click_page_point(ctx, x, y)
        except Exception:
            pass
        return True
    return False

async def _open_rambler_discord_reset_email(page) -> 'None':
    await _dismiss_rambler_overlays(page)
    await _ensure_rambler_inbox_folder(page)
    if not await _wait_rambler_inbox_list(page, timeout=35):
        emit('warning', 'RESOLVER', 'Rambler inbox list slow to load — continuing anyway')
    await _sleep(1.0)
    for attempt in range(25):
        _check_stop()
        await _dismiss_rambler_overlays(page)
        if await _click_rambler_reset_message(page):
            if await _wait_rambler_reset_email_body(page, timeout=20):
                await _sleep(1.5)
                return
            await _sleep(2.0)
            if await _wait_rambler_reset_email_body(page, timeout=15):
                return
        emit('info', 'RESOLVER', f'Looking for Discord password reset mail ({attempt + 1}/25)…')
        await _sleep(1.2)
    raise RuntimeError('Could not find Discord password reset email in Rambler inbox. Wait a few seconds after requesting reset and retry.')

def _valid_discord_reset_url(url: 'str') -> 'bool':
    href = str(url or '').strip().lower()
    if not href.startswith('http'):
        return False
    if 'click.discord.com' in href:
        return True
    if 'discord.com' in href and 'reset' in href:
        return True
    if 'discord.com' in href and 'token=' in href and 'password' in href:
        return True
    return False

_HARVEST_DISCORD_RESET_URL_JS = "\n(() => {\n  const ranked = [];\n  const reject = (href) => {\n    const h = (href || '').toLowerCase();\n    if (!h.startsWith('http')) return true;\n    const bare = h.split('?')[0].replace(/\\/$/, '');\n    if (bare === 'https://discord.com' || bare === 'https://www.discord.com') return true;\n  };\n  for (const a of document.querySelectorAll('a[href]')) {\n    const href = (a.href || '').trim();\n    if (!href || reject(href)) continue;\n    const h = href.toLowerCase();\n    const text = (a.innerText || a.textContent || '').trim().toLowerCase();\n    let score = 0;\n    if (h.includes('click.discord.com')) score += 50;\n    if (text.includes('reset password') || text.includes('reset your password')) score += 80;\n    if (h.includes('discord.com') && h.includes('reset')) score += 90;\n    if (text.includes('reset') && text.includes('password')) score += 70;\n    if (!score) continue;\n    ranked.push({ href, score });\n  }\n  ranked.sort((a, b) => b.score - a.score);\n  return ranked.length ? ranked[0].href : '';\n})()\n"

async def _harvest_discord_reset_url(page) -> 'str':
    raw = await evaluate_js(page, _HARVEST_DISCORD_RESET_URL_JS)
    if isinstance(raw, str) and _valid_discord_reset_url(raw):
        return raw.strip()
    urls = await _harvest_all_discord_verify_urls(page)
    for url in urls:
        if not _valid_discord_reset_url(url):
            continue
        return url
    return ''

def _url_is_discord_reset(url: 'str') -> 'bool':
    u = (url or '').lower()
    return 'discord.com/reset' in u or u.startswith('http') and '/reset' in u and 'discord' in u

async def _tab_is_discord_reset_form(tab) -> 'bool':
    url = (await _tab_url(tab)).lower()
    if _url_is_discord_reset(url):
        return True
    body = (await _tab_body_snippet(tab, 600)).lower()
    if 'change your password' in body:
        if 'new password' in body or 'password' in body:
            return True
    try:
        count = await evaluate_js(tab, 'document.querySelectorAll(\'input[type="password"], input[autocomplete="new-password"]\').length')
        if int(count or 0) >= 1:
            if 'discord' in url or 'change your password' in body:
                return True
    except Exception:
        pass
    return False

async def _find_discord_reset_tab(browser):
    '''Find discord.com/reset tab (email link), including background tabs.'''

    await _refresh_browser_tabs(browser)
    for tab in await _list_browser_tabs(browser):
        if 'rambler' in (await _tab_url(tab)).lower():
            continue
        if not _url_is_discord_reset(await _tab_url(tab)):
            continue
        return tab
    for tab in await _list_browser_tabs(browser):
        if 'rambler' in (await _tab_url(tab)).lower():
            continue
        await _activate_tab(tab)
        if not await _tab_is_discord_reset_form(tab):
            continue
        return tab

async def _wait_for_discord_reset_form(browser, timeout=75.0):
    emit('info', 'RESOLVER', 'Waiting for Discord Change Your Password page…')
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        hit = await _find_discord_reset_tab(browser)
        if hit is not None:
            await _activate_tab(hit)
            return hit
        await _sleep(0.65)

async def _wait_rambler_reset_email_body(page, timeout=30.0) -> 'bool':
    deadline = time.monotonic() + timeout
    script = "\n    (() => {\n      const t = ((document.body && document.body.innerText) || '').toLowerCase();\n      if (t.includes('reset') && t.includes('password') && t.includes('discord')) return true;\n      if (t.includes('change your password')) return true;\n      return [...document.querySelectorAll('a[href]')].some((el) => {\n        const h = (el.href || '').toLowerCase();\n        const label = (el.innerText || el.textContent || '').toLowerCase();\n        if (h.includes('click.discord.com') && label.includes('reset')) return true;\n        if (h.includes('discord.com') && h.includes('reset')) return true;\n        return label.includes('reset password') || label.includes('reset your password');\n      });\n    })()\n    "
    while time.monotonic() < deadline:
        _check_stop()
        if await evaluate_js(page, script):
            return True
        await _sleep(0.8)
    return False

async def _physical_click_reset_link(page, reset_url: 'str') -> 'bool':
    for ctx in await _rambler_contexts(page):
        coords = await evaluate_js(ctx, "\n            (() => {\n              const a = [...document.querySelectorAll('a[href]')].find((el) => {\n                const h = (el.href || el.getAttribute('href') || '').toLowerCase();\n                const t = (el.innerText || el.textContent || '').toLowerCase();\n                return h.includes('click.discord.com') || h.includes('discord.com/reset')\n                  || h.includes('/reset') || t.includes('reset password');\n              });\n              if (!a) return null;\n              const r = a.getBoundingClientRect();\n              return { x: r.left + r.width / 2, y: r.top + r.height / 2 };\n            })()\n            ")
        if not isinstance(coords, dict):
            continue
        if coords.get('x') is None:
            continue
        await click_page_point(ctx, float(coords['x']), float(coords['y']))
        emit('info', 'RESOLVER', 'Mouse click on Discord reset link in email')
        return True
    if reset_url:
        url_json = json.dumps(reset_url)
        return bool(await evaluate_js(page, f"(() => {{ window.open({url_json}, '_blank'); return true; }})()"))
    return False

async def _force_click_change_password(page) -> 'bool':
    await _activate_tab(page)
    try:
        submit = await page.query_selector('button[type="submit"]')
    except Exception:
        submit = None
    if submit:
        try:
            await safe_click(submit, 'Discord Change Password')
            emit('info', 'RESOLVER', 'Clicked Change Password (submit)')
        except Exception:
            pass
        return True
    if await _click_button_with_text(page, ('change password', 'reset password')):
        emit('info', 'RESOLVER', 'Clicked Change Password (text match)')
        return True
    coords = await evaluate_js(page, '\n        (() => {\n          const match = (el) => {\n            const t = (el.innerText || el.textContent || \'\').replace(/\\s+/g, \' \').trim().toLowerCase();\n            return t === \'change password\' || t === \'reset password\';\n          };\n          const el = [...document.querySelectorAll(\'button, [role="button"]\')].find(match);\n          if (!el) return null;\n          el.scrollIntoView({ block: \'center\' });\n          const r = el.getBoundingClientRect();\n          return { x: r.left + r.width / 2, y: r.top + r.height / 2 };\n        })()\n        ')
    if isinstance(coords, dict):
        if coords.get('x') is not None:
            await click_page_point(page, float(coords['x']), float(coords['y']))
            emit('info', 'RESOLVER', 'Clicked Change Password (mouse)')
            return True
    return False

async def _submit_discord_new_password(page, new_password: 'str') -> 'None':
    await _activate_tab(page)
    await _sleep(0.8)
    await _dismiss_discord_cookies(page)
    emit('info', 'RESOLVER', 'Filling New Password on discord.com/reset')
    field = await wait_for_selector(page, ['input[type="password"]', 'input[name="new-password"]', 'input[autocomplete="new-password"]'], timeout=90, step_name='Discord new password')
    await safe_click(field, 'New Password')
    try:
        await field.clear_input()
    except Exception:
        pass
    await field.send_keys(new_password)
    await _sleep(0.4)
    value_json = json.dumps(new_password)
    await evaluate_js(page, f'\n        (() => {{\n          const el = document.querySelector(\n            \'input[type="password"], input[name="new-password"], input[autocomplete="new-password"]\'\n          );\n          if (!el) return false;\n          el.value = {value_json};\n          el.dispatchEvent(new Event(\'input\', {{ bubbles: true }}));\n          el.dispatchEvent(new Event(\'change\', {{ bubbles: true }}));\n          return true;\n        }})()\n        ')
    await _sleep(0.35)
    if not await _force_click_change_password(page):
        raise RuntimeError('Could not click "Change Password" on Discord reset page.')
    deadline = time.monotonic() + 45.0
    while time.monotonic() < deadline:
        _check_stop()
        url = (await _tab_url(page)).lower()
        body = (await _tab_body_snippet(page, 400)).lower()
        if _url_is_discord_reset(url) and 'password has been reset' not in body and 'success' not in body:
            await _sleep(1.0)
            continue
        if not _url_is_discord_reset(url) or 'password has been reset' in body or 'log in' in body:
            emit('success', 'RESOLVER', 'Discord password changed on reset page')
            return
        await _sleep(1.0)
    emit('warning', 'RESOLVER', 'Reset page did not show success — continuing to login tab anyway')

async def _open_discord_reset_link(browser, mail_page, stealth_profile):
    from browser_stealth import apply_page_stealth
    reset_url = await _harvest_discord_reset_url(mail_page)
    if not reset_url:
        raise RuntimeError('No Discord password reset link found inside the Rambler email.')
    emit('info', 'RESOLVER', f'Opening Discord reset link ({len(reset_url)} chars)')
    before_ids = await _tab_id_set(browser)
    if await _physical_click_reset_link(mail_page, reset_url):
        reset_page = await _wait_for_discord_reset_form(browser, timeout=55)
    else:
        reset_page = None
    if not reset_page:
        await evaluate_js(mail_page, f"(() => {{ window.open({json.dumps(reset_url)}, '_blank'); return true; }})()")
        await _sleep(2.0)
        reset_page = await _wait_for_discord_reset_form(browser, timeout=45)
    if not reset_page:
        reset_page = await _wait_for_new_discord_tab(browser, before_ids, timeout=20)
    if not reset_page:
        reset_page = await _find_discord_reset_tab(browser)
    if reset_page:
        if not await _tab_is_discord_reset_form(reset_page):
            raise RuntimeError('Discord reset link did not open the Change Your Password page (discord.com/reset).')
    await apply_page_stealth(reset_page, stealth_profile)
    await _activate_tab(reset_page)
    return reset_page

async def _resolver_auto_password_reset(browser, discord_page, *, email: 'str', mail_password: 'str', stealth_profile, captcha_solver_enabled: 'bool') -> 'str':
    from browser_stealth import apply_page_stealth
    new_password = _generate_resolver_password()
    await _request_discord_password_reset(discord_page, email, captcha_solver_enabled=captcha_solver_enabled)
    mail_page = await browser.get(RAMBLER_MAIL_HOME, timeout=90, new_tab=True)
    await apply_page_stealth(mail_page, stealth_profile)
    mail_page = await _rambler_login(browser, mail_page, email, mail_password, stealth_profile)
    await _open_rambler_discord_reset_email(mail_page)
    if not await _wait_rambler_reset_email_body(mail_page, timeout=25):
        raise RuntimeError('Discord password reset email body did not load in Rambler.')
    reset_page = await _open_discord_reset_link(browser, mail_page, stealth_profile)
    await _submit_discord_new_password(reset_page, new_password)
    await _sleep(2.0)
    login_tab = await _resolve_discord_login_tab(browser, discord_page) or await _first_browser_tab(browser)
    if not login_tab:
        login_tab = discord_page
    emit('info', 'RESOLVER', 'Password reset done — first tab login with new password')
    await _activate_tab(login_tab)
    await _safe_page_get(login_tab, 'https://discord.com/login', timeout=90)
    await apply_page_stealth(login_tab, stealth_profile)
    await wait_for_selector(login_tab, ['input[name="email"]', 'input[name="password"]'], timeout=90, step_name='Discord login after password reset')
    await _fill_input(login_tab, 'input[name="email"]', email, 'email')
    await _fill_input(login_tab, 'input[name="password"]', new_password, 'password')
    await _sleep(0.35)
    if not await _force_click_discord_login(login_tab):
        await _submit_discord_login(login_tab)
    if captcha_solver_enabled:
        from discord_register import wait_for_captcha_cleared
        await wait_for_captcha_cleared(login_tab, context='discord login', timeout=420)
    emit('success', 'RESOLVER', f'Discord password auto-reset for {email} — new password saved for export')
    return new_password

async def _submit_discord_login(page) -> 'None':
    if await _click_button_with_text(page, ('log in', 'login')):
        return
    submit = await page.query_selector('button[type="submit"]')
    if submit:
        await safe_click(submit, 'Discord log in')
        return
    raise RuntimeError('Could not find Discord Log In button.')

async def _force_click_discord_login(page) -> 'bool':
    '''Physical + DOM click on the blue Log In control (first tab after IP authorize).'''

    await _activate_tab(page)
    await _sleep(0.4)
    await _dismiss_discord_cookies(page)
    try:
        submit = await page.query_selector('button[type="submit"]')
    except Exception:
        submit = None
    if submit:
        try:
            await safe_click(submit, 'Discord Log In')
            emit('info', 'RESOLVER', 'Clicked Discord Log In (submit button)')
        except Exception:
            pass
        return True
    try:
        buttons = await page.query_selector_all('button, [role="button"]')
    except Exception:
        buttons = []
    for el in buttons or []:
        try:
            label = str(await evaluate_js(el, "(e) => (e.innerText || e.textContent || '').replace(/\\s+/g,' ').trim().toLowerCase()") or '')
            if label in ('log in', 'login'):
                try:
                    try:
                        await safe_click(el, 'Discord Log In')
                        emit('info', 'RESOLVER', 'Clicked Discord Log In (button text)')
                    except Exception:
                        pass
                except Exception:
                    continue
                return True
        except Exception:
            continue
    if await _click_button_with_text(page, ('log in', 'login')):
        emit('info', 'RESOLVER', 'Clicked Discord Log In (JS)')
        return True
    coords = await evaluate_js(page, '\n        (() => {\n          const match = (el) => {\n            const t = (el.innerText || el.textContent || \'\').replace(/\\s+/g, \' \').trim().toLowerCase();\n            return t === \'log in\' || t === \'login\';\n          };\n          const pick = [...document.querySelectorAll(\'button[type="submit"], button, [role="button"]\')].find(match);\n          if (!pick) return null;\n          pick.scrollIntoView({ block: \'center\' });\n          const r = pick.getBoundingClientRect();\n          if (r.width < 8 || r.height < 8) return null;\n          return { x: r.left + r.width / 2, y: r.top + r.height / 2 };\n        })()\n        ')
    if isinstance(coords, dict):
        if coords.get('x') is not None:
            await click_page_point(page, float(coords['x']), float(coords['y']))
            emit('info', 'RESOLVER', 'Clicked Discord Log In (mouse)')
            return True
    return False

async def _discord_login_succeeded(page) -> 'bool':
    href = str(await evaluate_js(page, "location.href || ''") or '').lower()
    if '/channels' not in href:
        if '/app' in href or '/login' not in href and 'discord.com' in href:
            return True
    return False

async def _attempt_discord_login(page, email: 'str', password: 'str', *, captcha_solver_enabled: 'bool'=False) -> 'str':
    '''Return: success | new_location | password_reset | error'''

    await _fill_input(page, 'input[name="email"]', email, 'email')
    await _fill_input(page, 'input[name="password"]', password, 'password')
    await _sleep(0.4)
    await _submit_discord_login(page)
    if captcha_solver_enabled:
        from discord_register import wait_for_captcha_cleared
        await wait_for_captcha_cleared(page, context='discord login', timeout=420)
    await _sleep(3.5)
    for _ in range(24):
        _check_stop()
        if await _discord_password_reset_required(page):
            return 'password_reset'
        if await _discord_new_location_detected(page):
            return 'new_location'
        href = str(await evaluate_js(page, "location.href || ''") or '').lower()
        if '/channels' not in href:
            if '/app' in href or '/login' not in href and 'discord.com' in href:
                return 'success'
        await _sleep(1.0)
    body = str(await evaluate_js(page, "document.body ? document.body.innerText.slice(0, 400) : ''") or '')
    if await _discord_password_reset_required(page):
        return 'password_reset'
    if await _discord_new_location_detected(page):
        return 'new_location'
    if 'password' in body.lower() and 'incorrect' in body.lower():
        return 'error'
    return 'error'

async def _rambler_login(browser, page, email: 'str', password: 'str', stealth_profile):
    login_page = await _open_rambler_mail_login_surface(browser, page, stealth_profile)
    emit('info', 'RESOLVER', 'Waiting for Rambler auth form…')
    login_ctx = await _wait_rambler_login_surface(login_page, timeout=60)
    await _sleep(0.8)
    if not await _rambler_perform_login(login_page, email, password):
        emit('info', 'RESOLVER', 'Using fallback typing for Rambler ╨ƒ╨╛╤ç╤é╨░ / ╨ƒ╨░╤Ç╨╛╨╗╤î fields')
        await _fill_rambler_input(login_ctx, _RAMBLER_LOGIN_SELECTORS, email, 'email')
        await _sleep(0.35)
        await _fill_rambler_input(login_ctx, _RAMBLER_PASSWORD_SELECTORS, password, 'password')
        await _sleep(0.35)
        await _submit_rambler_login(login_ctx)
    await _sleep(2.5)
    for _ in range(45):
        _check_stop()
        if not await _rambler_still_on_login(login_page):
            break
        body = str(await evaluate_js(login_page, "document.body ? document.body.innerText.slice(0, 400) : ''") or '').lower()
        if await _rambler_auth_disabled(login_page):
            raise RuntimeError('Rambler blocked login (project authorization disabled). Use mail.rambler.ru only — do not open id.rambler.ru directly.')
        if any((word in body for word in ('╨╜╨╡╨▓╨╡╤Ç╨╜', '╨╛╤ê╨╕╨▒╨║', 'incorrect', 'invalid', 'wrong password'))):
            raise RuntimeError('Rambler rejected the email or password.')
        await _sleep(1.0)
    else:
        raise RuntimeError('Rambler login timed out — still on the Russian login page.')
    return await _wait_rambler_mail_inbox(browser, login_page, stealth_profile)

async def _dismiss_rambler_overlays(page) -> 'None':
    dismiss_js = '\n    (() => {\n      const norm = (s) => (s || \'\').replace(/\\s+/g, \' \').trim().toLowerCase();\n      const want = [\'block\', \'╨╖╨░╨┐╤Ç╨╡╤é╨╕╤é╤î\', \'╨▒╨╗╨╛╨║╨╕╤Ç╨╛╨▓╨░╤é╤î\', \'╨╜╨╡ ╤ü╨╡╨╣╤ç╨░╤ü\', \'not now\', \'close\', \'╨╖╨░╨║╤Ç╤ï╤é╤î\', \'×\', \'Γ£ò\'];\n      for (const btn of document.querySelectorAll(\'button, [role="button"], a\')) {\n        const text = norm(btn.innerText || btn.textContent || btn.getAttribute(\'aria-label\'));\n        if (want.some((w) => text === w || text.includes(w))) {\n          btn.click();\n          return \'dismissed\';\n        }\n      }\n      return \'\';\n    })()\n    '
    await evaluate_js(page, dismiss_js)
    try:
        await close_open_dropdown(page)
    except Exception:
        return

async def _wait_rambler_inbox_list(page, timeout=40.0) -> 'bool':
    deadline = time.monotonic() + timeout
    probe = '\n    (() => {\n      const body = ((document.body && document.body.innerText) || \'\').toLowerCase();\n      if (body.includes(\'verify discord login\')) return true;\n      if (body.includes(\'discord\') && body.includes(\'╨▓╤à╨╛╨┤╤Å╤ë\')) return true;\n      const links = [...document.querySelectorAll(\'a[href*="INBOX"], a[href*="/message/"]\')];\n      return links.length > 2;\n    })()\n    '
    while time.monotonic() < deadline:
        _check_stop()
        if await evaluate_js(page, probe):
            return True
        await _sleep(0.8)
    return False

_RAMBLER_PICK_DISCORD_MAIL_JS = '\n(() => {\n  function norm(s) {\n    return (s || \'\').replace(/\\s+/g, \' \').trim().toLowerCase();\n  }\n  function subjectScore(subject) {\n    const s = norm(subject);\n    if (!s.includes(\'discord\')) return -100;\n    if (s.includes(\'verify email address\')) return -100;\n    if (s.includes(\'two-factor\') || s.includes(\'authentication code\')) return -80;\n    if (s.includes(\'verify discord login from new location\')) return 100;\n    if (s.includes(\'verify discord login\')) return 95;\n    if (s.includes(\'new location\') && (s.includes(\'login\') || s.includes(\'verify\'))) return 90;\n    return -50;\n  }\n  function rowSubject(row) {\n    const raw = (row.innerText || row.textContent || \'\').trim();\n    const lines = raw.split(/\\n+/).map((line) => norm(line)).filter(Boolean);\n    for (const line of lines) {\n      if (line.includes(\'verify\') && line.includes(\'discord\')) return line;\n      if (line.includes(\'new location\')) return line;\n    }\n    return lines[0] || norm(raw).slice(0, 160);\n  }\n  function collectInboxRows() {\n    const rows = [];\n    const seen = new Set();\n    const anchors = [...document.querySelectorAll(\'a[href*="INBOX"], a[href*="/folder/"]\')];\n    for (const a of anchors) {\n      const href = (a.getAttribute(\'href\') || \'\').toLowerCase();\n      if (!href.includes(\'inbox\')) continue;\n      if (seen.has(href)) continue;\n      const r = a.getBoundingClientRect();\n      if (r.width < 60 || r.height < 18 || r.height > 140) continue;\n      const text = norm(a.innerText || a.textContent);\n      if (text.length > 220) continue;\n      seen.add(href);\n      rows.push(a);\n    }\n    return rows;\n  }\n  const rows = collectInboxRows();\n  const ranked = [];\n  for (const row of rows) {\n    const subject = rowSubject(row);\n    const score = subjectScore(subject);\n    if (score < 80) continue;\n    const r = row.getBoundingClientRect();\n    ranked.push({\n      score,\n      y: r.top,\n      x: r.left + r.width / 2,\n      cy: r.top + r.height / 2,\n      subject,\n      row,\n    });\n  }\n  if (!ranked.length) {\n    return { ok: false, reason: \'no_new_location_mail\' };\n  }\n  ranked.sort((a, b) => b.score - a.score || a.y - b.y);\n  const best = ranked[0];\n  best.row.scrollIntoView({ block: \'center\', behavior: \'instant\' });\n  try {\n    best.row.click();\n    return {\n      ok: true,\n      reason: \'new_location_login\',\n      subject: best.subject,\n      x: best.x,\n      y: best.cy,\n    };\n  } catch (e) {\n    return { ok: false, reason: \'click_failed\' };\n  }\n})()\n'

async def _click_rambler_discord_message(page) -> 'bool':
    await _dismiss_rambler_overlays(page)
    for ctx in await _rambler_contexts(page):
        result = await evaluate_js(ctx, _RAMBLER_PICK_DISCORD_MAIL_JS)
        if not isinstance(result, dict):
            continue
        if not result.get('ok'):
            continue
        subj = str(result.get('subject') or 'Verify Discord Login from New Location')
        emit('info', 'RESOLVER', f'Opened inbox message: {subj[:80]}')
        try:
            x = float(result.get('x') or 0)
            y = float(result.get('y') or 0)
            if x > 2 and y > 2:
                await click_page_point(ctx, x, y)
        except Exception:
            pass
        return True
    return False

async def _wait_rambler_email_body(page, timeout=30.0) -> 'bool':
    deadline = time.monotonic() + timeout
    script = "\n    (() => {\n      const t = ((document.body && document.body.innerText) || '').toLowerCase();\n      if (t.includes('verify email address for discord')) return false;\n      if (t.includes('verify login') && (t.includes('new location') || t.includes('click.discord.com'))) {\n        return true;\n      }\n      const a = [...document.querySelectorAll('a[href]')].find((el) => {\n        const h = (el.href || '').toLowerCase();\n        if (h.includes('click.discord.com')) return true;\n        const label = (el.innerText || el.textContent || '').toLowerCase();\n        return label.includes('verify login');\n      });\n      return Boolean(a);\n    })()\n    "
    while time.monotonic() < deadline:
        _check_stop()
        if await evaluate_js(page, script):
            return True
        await _sleep(0.8)
    return False

async def _ensure_rambler_inbox_folder(page) -> 'None':
    script = '\n    (() => {\n      const links = [...document.querySelectorAll(\'a[href], button, [role="button"], span, div\')];\n      for (const el of links) {\n        const href = (el.getAttribute(\'href\') || \'\').toLowerCase();\n        const text = (el.innerText || el.textContent || \'\').replace(/\\s+/g, \' \').trim().toLowerCase();\n        if (href.includes(\'/folder/inbox\') || href.includes(\'inbox\')) {\n          el.click();\n          return true;\n        }\n        if (text === \'╨▓╤à╨╛╨┤╤Å╤ë╨╕╨╡\' || text.startsWith(\'╨▓╤à╨╛╨┤╤Å╤ë\')) {\n          el.click();\n          return true;\n        }\n      }\n      return false;\n    })()\n    '
    await evaluate_js(page, script)
    await _sleep(1.5)

async def _open_rambler_discord_verify_email(page) -> 'None':
    await _dismiss_rambler_overlays(page)
    await _ensure_rambler_inbox_folder(page)
    if not await _wait_rambler_inbox_list(page, timeout=35):
        emit('warning', 'RESOLVER', 'Rambler inbox list slow to load — continuing anyway')
    await _sleep(1.0)
    for attempt in range(20):
        _check_stop()
        await _dismiss_rambler_overlays(page)
        if await _click_rambler_discord_message(page):
            if await _wait_rambler_email_body(page, timeout=20):
                emit('info', 'RESOLVER', 'Discord verification email opened in Rambler')
                await _sleep(1.5)
                return
            emit('warning', 'RESOLVER', 'Clicked inbox row — waiting for email body…')
            await _sleep(2.0)
            if await _wait_rambler_email_body(page, timeout=15):
                return
        emit('info', 'RESOLVER', f'Looking for Discord verify mail in inbox ({attempt + 1}/20)…')
        await _sleep(1.0)
    raise RuntimeError('Could not find “Verify Discord Login from New Location” in Rambler inbox (ignored older Discord mails like “Verify Email Address”). Wait for the new-location email after Discord login, dismiss notification popups, then retry.')

def _valid_discord_verify_url(url: 'str') -> 'bool':
    href = str(url or '').strip()
    if not href.lower().startswith('http'):
        return False
    lower = href.lower()
    if 'click.discord.com' in lower:
        return True
    if 'discord.com' in lower:
        if any((part in lower for part in ('verify', 'authorize', 'token=', 'code=', 'state='))):
            return True
    bare = lower.split('?')[0].rstrip('/')
    if bare.endswith('discord.com') or bare.endswith('discord.com/login'):
        return False
    return False

_HARVEST_DISCORD_VERIFY_URL_JS = "\n(() => {\n  const ranked = [];\n  const reject = (href) => {\n    const h = (href || '').toLowerCase();\n    if (!h.startsWith('http')) return true;\n    if (h.includes('discord.com/blog') || h.includes('discordstatus.com')) return true;\n    const bare = h.split('?')[0].replace(/\\/$/, '');\n    if (bare === 'https://discord.com' || bare === 'https://www.discord.com') return true;\n  };\n  for (const a of document.querySelectorAll('a[href]')) {\n    const href = (a.href || '').trim();\n    if (!href || reject(href)) continue;\n    const h = href.toLowerCase();\n    const text = (a.innerText || a.textContent || '').trim().toLowerCase();\n    let score = 0;\n    if (h.includes('click.discord.com')) score = 100;\n    else if (text.includes('verify login')) score = 95;\n    else if (h.includes('discord.com') && (h.includes('verify') || h.includes('authorize'))) score = 80;\n    else continue;\n    ranked.push({ href, score });\n  }\n  ranked.sort((a, b) => b.score - a.score);\n  return ranked.length ? ranked[0].href : '';\n})()\n"
_COLLECT_CLICK_DISCORD_URLS_JS = '\n(() => {\n  const urls = new Set();\n  const html = (document.documentElement && document.documentElement.innerHTML) || \'\';\n  const re = /https?:\\/\\/click\\.discord\\.com\\/ls\\/click\\?[^"\'\\\\s<>]+/gi;\n  let match;\n  while ((match = re.exec(html))) {\n    urls.add(match[0].replace(/&amp;/g, \'&\'));\n  }\n  for (const a of document.querySelectorAll(\'a[href]\')) {\n    const raw = (a.getAttribute(\'href\') || a.href || \'\').trim();\n    if (raw.toLowerCase().includes(\'click.discord.com\')) {\n      try {\n        urls.add(new URL(raw, location.href).href);\n      } catch (e) {\n        urls.add(raw);\n      }\n    }\n  }\n  return [...urls];\n})()\n'

def _best_click_discord_url(urls: 'list[str]') -> 'str':
    candidates = [str(u or '').strip() for u in urls if _valid_discord_verify_url(u)]
    if not candidates:
        return ''
    return max(candidates, key=len)

async def _harvest_all_discord_verify_urls(page) -> 'list[str]':
    collected = []
    for ctx in await _rambler_contexts(page):
        batch = await evaluate_js(ctx, _COLLECT_CLICK_DISCORD_URLS_JS)
        if isinstance(batch, list):
            collected.extend((str(u) for u in batch if u))
        single = str(await evaluate_js(ctx, _HARVEST_DISCORD_VERIFY_URL_JS) or '').strip()
        if single:
            collected.append(single)
    seen = set()
    out = []
    for url in collected:
        if url not in seen:
            seen.add(url)
            out.append(url)
    return out

async def _harvest_discord_verify_url(page) -> 'str':
    return _best_click_discord_url(await _harvest_all_discord_verify_urls(page))

async def _find_verify_login_link_element(page):
    for ctx in await _rambler_contexts(page):
        try:
            anchors = await ctx.query_selector_all('a[href*="click.discord.com"]')
        except Exception:
            anchors = []
        if anchors:
            if len(anchors) == 1:
                return anchors[0], ctx
            pick = await evaluate_js(ctx, '\n                (() => {\n                  const list = [...document.querySelectorAll(\'a[href*="click.discord.com"]\')];\n                  for (let i = 0; i < list.length; i++) {\n                    const t = (list[i].innerText || list[i].textContent || \'\').toLowerCase();\n                    if (t.includes(\'verify login\')) return i;\n                  }\n                  return 0;\n                })()\n                ')
            index = int(pick) if isinstance(pick, (int, float)) else 0
            if 0 <= index < len(anchors):
                return index
            return anchors[index], ctx
        pick_idx = await evaluate_js(ctx, "\n            (() => {\n              const list = [...document.querySelectorAll('a[href]')];\n              for (let i = 0; i < list.length; i++) {\n                const t = (list[i].innerText || list[i].textContent || '').toLowerCase();\n                const h = (list[i].getAttribute('href') || list[i].href || '').toLowerCase();\n                if (t.includes('verify login') && h.startsWith('http')) return i;\n              }\n              return -1;\n            })()\n            ")
        if not isinstance(pick_idx, int):
            continue
        if pick_idx >= 0:
            try:
                anchors = await ctx.query_selector_all('a')
                if pick_idx < len(anchors):
                    return anchors[0], ctx
            except Exception:
                continue
    return (None, None)

async def _dismiss_discord_cookies(page) -> 'None':
    script = '\n    (() => {\n      const want = /accept all|allow all|agree|╨┐╤Ç╨╕╨╜╤Å╤é╤î|╤Ç╨░╨╖╤Ç╨╡╤ê╨╕╤é╤î/i;\n      for (const b of document.querySelectorAll(\'button, [role="button"]\')) {\n        const t = (b.innerText || b.textContent || \'\').trim();\n        if (want.test(t)) { b.click(); return true; }\n      }\n      return false;\n    })()\n    '
    await evaluate_js(page, script)

async def _open_verify_via_window_open(page, url: 'str') -> 'bool':
    url_json = json.dumps(url)
    script = f"(() => {{ window.open({url_json}, '_blank'); return true; }})()"
    return bool(await evaluate_js(page, script))

async def _refresh_browser_tabs(browser) -> 'None':
    refresh = getattr(browser, 'update_targets', None)
    if callable(refresh):
        try:
            await refresh()
        except Exception:
            return

async def _list_browser_tabs(browser) -> 'list':
    await _refresh_browser_tabs(browser)
    tabs = list(getattr(browser, 'tabs', []) or [])
    return [tab for tab in tabs if not getattr(tab, 'closed', False)]

async def _tab_id_set(browser) -> 'set[int]':
    return {id(tab) for tab in await _list_browser_tabs(browser)}

async def _tab_url(tab) -> 'str':
    direct = str(getattr(tab, 'url', '') or '').strip()
    if direct and direct not in ('about:blank', 'chrome://newtab/'):
        return direct
    try:
        href = str(await evaluate_js(tab, "location.href || ''") or '').strip()
        if href:
            return href
    except Exception:
        pass
    return direct

def _url_is_ip_authorize(url: 'str') -> 'bool':
    u = (url or '').lower()
    return 'authorize-ip' in u or 'authorize_ip' in u or '/authorize-ip' in u or 'authorizeip' in u

async def _tab_body_snippet(tab, limit: 'int'=600) -> 'str':
    try:
        return str(await evaluate_js(tab, f"document.body ? document.body.innerText.slice(0, {int(limit)}) : ''") or '')
    except Exception:
        return ''

async def _find_ip_authorized_tab(browser):
    '''Find the email-link tab even when it is in the background (stale tab.url on inactive targets).'''

    await _refresh_browser_tabs(browser)
    for tab in await _list_browser_tabs(browser):
        url = (await _tab_url(tab)).lower()
        if 'rambler' in url:
            continue
        if not _url_is_ip_authorize(url):
            continue
        return tab
    for tab in await _list_browser_tabs(browser):
        url = (await _tab_url(tab)).lower()
        if 'rambler' in url:
            continue
        if 'discord' not in url:
            if 'about:blank' not in url:
                continue
        was_active = False
        try:
            await _activate_tab(tab)
            was_active = True
            url = (await _tab_url(tab)).lower()
            if _url_is_ip_authorize(url):
                if was_active:
                    await _sleep(0.15)
                    return tab
                return
        except Exception:
            if not was_active:
                pass
            continue
        try:
            body = (await _tab_body_snippet(tab)).lower()
            if 'ip address authorized' in body or 'ip authorized' in body:
                if was_active:
                    await _sleep(0.15)
                    return tab
                return
        except Exception:
            if not was_active:
                pass
            continue
        if was_active:
            await _sleep(0.15)

async def _wait_until_ip_authorized(browser, timeout: 'float'=75.0):
    emit('info', 'RESOLVER', 'Waiting for IP Address Authorized tab (from email link)…')
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        hit = await _find_ip_authorized_tab(browser)
        if hit is not None:
            emit('success', 'RESOLVER', 'Discord IP address authorized (email link tab)')
            return hit
        await _sleep(0.65)
    raise RuntimeError('Timed out waiting for Discord IP authorization page.')

async def _activate_tab(tab) -> 'None':
    if not tab:
        return
    activate = getattr(tab, 'activate', None)
    if callable(activate):
        try:
            await activate()
            await _sleep(0.35)
        except Exception:
            return

async def _first_browser_tab(browser):
    '''Oldest tab in the window (first opened — usually the original Discord login tab).'''

    await _refresh_browser_tabs(browser)
    for tab in await _list_browser_tabs(browser):
        if getattr(tab, 'closed', False):
            continue
        return tab

async def _resolve_discord_login_tab(browser, preferred=None):
    '''Tab to use for Discord login after IP authorize — prefer the first tab, not the email link tab.'''

    if preferred is not None and not getattr(preferred, 'closed', False):
        url = (await _tab_url(preferred)).lower()
        if 'rambler' not in url and not _url_is_ip_authorize(url):
            return preferred
    first = await _first_browser_tab(browser)
    if first is not None:
        url = (await _tab_url(first)).lower()
        if not _url_is_ip_authorize(url):
            return first
    for tab in await _list_browser_tabs(browser):
        url = (await _tab_url(tab)).lower()
        if _url_is_ip_authorize(url) or 'click.discord.com' in url:
            continue
        if 'discord.com' not in url:
            continue
        return tab
    return preferred or first

async def _resolve_authorize_ip_tab(browser, hint=None):
    found = await _find_ip_authorized_tab(browser)
    if found is not None:
        return found
    if hint is not None:
        if await _tab_is_ip_authorized(hint):
            return hint
    return await _pick_discord_auth_tab(browser)

async def _tab_is_ip_authorized(tab) -> 'bool':
    url = (await _tab_url(tab)).lower()
    if _url_is_ip_authorize(url):
        return True
    if not await _page_text_contains(tab, 'ip address authorized'):
        if await _page_text_contains(tab, 'ip authorized'):
            return True
    body = (await _tab_body_snippet(tab)).lower()
    return 'ip address authorized' in body or 'ip authorized' in body

async def _pick_discord_auth_tab(browser):
    for tab in await _list_browser_tabs(browser):
        url = (await _tab_url(tab)).lower()
        if 'rambler' in url:
            continue
        if not await _tab_is_ip_authorized(tab):
            continue
        return tab
    for tab in await _list_browser_tabs(browser):
        url = (await _tab_url(tab)).lower()
        if 'rambler' in url:
            continue
        if 'click.discord.com' not in url:
            continue
        return tab
    for tab in await _list_browser_tabs(browser):
        url = (await _tab_url(tab)).lower()
        if 'rambler' in url:
            continue
        if 'discord.com' not in url:
            continue
        bare = url.split('?')[0].rstrip('/')
        if bare.endswith('discord.com'):
            continue
        return tab

async def _wait_for_new_discord_tab(browser, before_ids: 'set[int]', timeout=50.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        for tab in await _list_browser_tabs(browser):
            if id(tab) in before_ids:
                continue
            url = (await _tab_url(tab)).lower()
            if 'rambler' in url:
                continue
            if 'discord' in url or 'click.discord' in url:
                return tab
                await _sleep(0.5)
                if time.monotonic() < deadline:
                    continue

async def _physical_click_verify_login(page, verify_url: 'str') -> 'bool':
    anchor, ctx = await _find_verify_login_link_element(page)
    if not anchor:
        return False
    try:
        await safe_click(anchor, 'Rambler Verify Login link')
        emit('info', 'RESOLVER', 'Physical click on Verify Login in Rambler email')
    except Exception as error:
        emit('warning', 'RESOLVER', f'Verify Login click via element failed: {error}')
        if verify_url:
            coords = await evaluate_js(ctx, '\n                (() => {\n                  const a = [...document.querySelectorAll(\'a[href*="click.discord.com"], a\')].find((el) => {\n                    const h = (el.getAttribute(\'href\') || el.href || \'\').toLowerCase();\n                    const t = (el.innerText || \'\').toLowerCase();\n                    return h.includes(\'click.discord.com\') || t.includes(\'verify login\');\n                  });\n                  if (!a) return null;\n                  const r = a.getBoundingClientRect();\n                  return { x: r.left + r.width / 2, y: r.top + r.height / 2 };\n                })()\n                ')
            if isinstance(coords, dict):
                if coords.get('x') is not None:
                    await click_page_point(ctx, float(coords['x']), float(coords['y']))
                    emit('info', 'RESOLVER', 'Mouse click on Verify Login coordinates')
                    return True
        return False
    return True

async def _wait_for_ip_auth_on_any_tab(browser, timeout=90.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        hit = await _find_ip_authorized_tab(browser)
        if hit is not None:
            return hit
        await _sleep(0.65)

async def _open_discord_ip_authorize(browser, mail_page, stealth_profile):
    from browser_stealth import apply_page_stealth
    body = str(await evaluate_js(mail_page, "document.body ? document.body.innerText.slice(0, 600) : ''") or '').lower()
    if 'verify email address for discord' in body and 'new location' not in body:
        raise RuntimeError('Wrong Discord email opened (account verify). Need “Verify Discord Login from New Location”.')
    all_urls = await _harvest_all_discord_verify_urls(mail_page)
    verify_url = _best_click_discord_url(all_urls)
    if not verify_url:
        raise RuntimeError('No click.discord.com Verify Login URL found inside the Rambler email body.')
    emit('info', 'RESOLVER', f'Using Discord tracking link ({len(verify_url)} chars)')
    before_ids = await _tab_id_set(browser)
    auth_page = None
    if await _physical_click_verify_login(mail_page, verify_url):
        auth_page = await _wait_for_ip_auth_on_any_tab(browser, timeout=60)
    elif not await _find_ip_authorized_tab(browser):
        emit('info', 'RESOLVER', 'window.open from Rambler mail context')
        if await _open_verify_via_window_open(mail_page, verify_url):
            auth_page = await _wait_for_ip_auth_on_any_tab(browser, timeout=60)
    if not await _find_ip_authorized_tab(browser):
        if auth_page:
            if not await _tab_is_ip_authorized(auth_page):
                if 'click.discord.com' not in (await _tab_url(auth_page or mail_page)).lower():
                    emit('info', 'RESOLVER', 'Navigating Rambler tab to full click.discord.com URL')
                    await _safe_page_get(mail_page, verify_url, timeout=120)
                    await apply_page_stealth(mail_page, stealth_profile)
                    await _sleep(4.0)
        auth_page = await _wait_for_ip_auth_on_any_tab(browser, timeout=45)
    await _wait_until_ip_authorized(browser, timeout=75.0)
    return await _find_ip_authorized_tab(browser)

async def _find_discord_login_button_coords(page):
    return await evaluate_js(page, '\n        (() => {\n          const match = (el) => {\n            const t = (el.innerText || el.textContent || el.value || el.getAttribute(\'aria-label\') || \'\')\n              .replace(/\\s+/g, \' \').trim().toLowerCase();\n            return t === \'log in\' || t === \'login\';\n          };\n          const nodes = [...document.querySelectorAll(\'button, a, [role="button"], div[role="button"], span[role="button"]\')];\n          for (const el of nodes) {\n            if (!match(el)) continue;\n            const r = el.getBoundingClientRect();\n            if (r.width < 8 || r.height < 8) continue;\n            el.scrollIntoView({ block: \'center\', inline: \'center\' });\n            const r2 = el.getBoundingClientRect();\n            return { x: r2.left + r2.width / 2, y: r2.top + r2.height / 2 };\n          }\n          return null;\n        })()\n        ')

async def _click_discord_authorize_login_button(page) -> 'bool':
    await _activate_tab(page)
    await _sleep(0.5)
    try:
        nodes = await page.query_selector_all('button, a, [role="button"]')
    except Exception:
        nodes = []
    for el in nodes or []:
        try:
            label = str(await evaluate_js(el, "(e) => (e.innerText || e.textContent || e.value || '').replace(/\\s+/g,' ').trim().toLowerCase()") or '')
            if label in ('log in', 'login'):
                try:
                    try:
                        await safe_click(el, 'Discord authorize-ip Log In')
                    except Exception:
                        pass
                except Exception:
                    continue
                return True
        except Exception:
            continue
    if await _click_button_with_text(page, ('log in', 'login')):
        return True
    coords = await _find_discord_login_button_coords(page)
    if isinstance(coords, dict):
        if coords.get('x') is not None:
            await click_page_point(page, float(coords['x']), float(coords['y']))
            emit('info', 'RESOLVER', 'Mouse click on Discord Log In (authorize-ip)')
            return True
    script = '\n    (() => {\n      const nodes = [...document.querySelectorAll(\'button, a, [role="button"], div[role="button"]\')];\n      for (const el of nodes) {\n        const t = (el.innerText || el.textContent || \'\').replace(/\\s+/g, \' \').trim().toLowerCase();\n        if (t === \'log in\' || t === \'login\') {\n          el.scrollIntoView({ block: \'center\' });\n          el.click();\n          return true;\n        }\n      }\n      return false;\n    })()\n    '
    return bool(await evaluate_js(page, script))

async def _discord_login_after_ip_auth(browser, login_page, *, email: 'str', password: 'str', token_capture, stealth_profile, captcha_solver_enabled: 'bool') -> 'tuple[str, str]':
    from browser_stealth import apply_page_stealth
    emit('success', 'RESOLVER', 'IP authorized in email tab — switching to first tab to log in again')
    await _sleep(1.0)
    login_page = await _resolve_discord_login_tab(browser, login_page)
    if login_page is None:
        login_page = await _first_browser_tab(browser)
    if not login_page:
        raise RuntimeError('No Discord login tab found after IP authorization.')
    await _activate_tab(login_page)
    await apply_page_stealth(login_page, stealth_profile)
    if await _discord_password_reset_required(login_page):
        password = await _resolver_auto_password_reset(browser, login_page, email=email, mail_password=password, stealth_profile=stealth_profile, captcha_solver_enabled=captcha_solver_enabled)
        await wait_for_selector(login_page, ['input[name="email"]', 'input[name="password"]'], timeout=90, step_name='Discord login after auto-reset')
    async def _login_form_visible() -> 'bool':
        try:
            email_field = await login_page.query_selector('input[name="email"]')
            pass_field = await login_page.query_selector('input[name="password"]')
        except Exception:
            return False
        return bool(email_field and pass_field)

    if not await _login_form_visible():
        emit('info', 'RESOLVER', 'First tab has no login form — opening discord.com/login')
        await _safe_page_get(login_page, 'https://discord.com/login', timeout=90)
        await apply_page_stealth(login_page, stealth_profile)
        await wait_for_selector(login_page, ['input[name="email"]', 'input[name="password"]'], timeout=90, step_name='Discord login (first tab after IP authorize)')
    await token_capture.stop()
    await token_capture.start(login_page)
    emit('info', 'RESOLVER', 'First tab — refilling login and clicking Log In after IP authorize')
    await _fill_input(login_page, 'input[name="email"]', email, 'email')
    await _fill_input(login_page, 'input[name="password"]', password, 'password')
    await _sleep(0.35)
    clicked = await _force_click_discord_login(login_page)
    if not clicked:
        await _submit_discord_login(login_page)
    if captcha_solver_enabled:
        from discord_register import wait_for_captcha_cleared
        await wait_for_captcha_cleared(login_page, context='discord login', timeout=420)
    deadline = time.monotonic() + 90.0
    wait_started = time.monotonic()
    clicked_twice = False
    while time.monotonic() < deadline:
        _check_stop()
        try:
            pending = await token_capture.wait_for_value(timeout=0.35)
            if pending and len(pending) > 50:
                return pending, password
        except Exception:
            pass
        if await _discord_login_succeeded(login_page):
            break
        if await _discord_password_reset_required(login_page):
            password = await _resolver_auto_password_reset(browser, login_page, email=email, mail_password=password, stealth_profile=stealth_profile, captcha_solver_enabled=captcha_solver_enabled)
            await _fill_input(login_page, 'input[name="email"]', email, 'email')
            await _fill_input(login_page, 'input[name="password"]', password, 'password')
            await _force_click_discord_login(login_page)
        body = (await _tab_body_snippet(login_page, 400)).lower()
        if 'password' in body and 'incorrect' in body:
            raise RuntimeError('Discord rejected login on first tab (check email/password).')
        if not clicked_twice:
            if time.monotonic() - wait_started > 8.0:
                emit('info', 'RESOLVER', 'Retrying Log In click on first tab')
                await _force_click_discord_login(login_page)
                clicked_twice = True
        await _sleep(1.0)
    await _sleep(2.0)
    token = await _wait_discord_token(token_capture, timeout=90)
    return token, password

async def _wait_discord_token(token_capture, timeout=90.0) -> 'str':
    token = await token_capture.wait_for_value(timeout=timeout)
    if token and len(token) > 50:
        return token
    raise RuntimeError('Could not capture a new Discord token after login.')

async def resolve_account_async(entry: 'dict', *, browser_name: 'str'='Brave', captcha_solver_enabled: 'bool'=True) -> 'dict':
    from browser_stealth import (apply_page_stealth, enrich_truedriver_start_kwargs, prime_browser_locale, start_truedriver_browser, stealth_log_line)
    from discord_register import _registration_extension_launch
    from luna_runtime import find_browser_executable
    from token_capture import DiscordTokenCapture
    email = str(entry.get('email') or '').strip()
    password = str(entry.get('password') or '').strip()
    old_token = str(entry.get('token') or '').strip()
    if not email or not password:
        raise RuntimeError('Missing email or password.')
    if '@rambler.' not in email.lower():
        emit('warning', 'RESOLVER', f'{email} is not a Rambler address — Rambler webmail flow may fail.')
    engine = 'Brave' if browser_name == 'Brave' else 'Chromium'
    executable = find_browser_executable(engine)
    if not executable:
        raise RuntimeError('Chrome/Brave not found.')
    browser_args, captcha_setup_url, captcha_setup_kind = _registration_extension_launch(captcha_solver_enabled=captcha_solver_enabled)
    profile_dir = tempfile.mkdtemp(prefix='luna-resolver-')
    start_kwargs = {'headless': False, 'browser_executable_path': executable, 'user_data_dir': profile_dir, 'browser_args': browser_args or None}
    stealth_profile = enrich_truedriver_start_kwargs(start_kwargs, executable)
    if stealth_profile:
        emit('info', 'STEALTH', stealth_log_line())
    browser = await start_truedriver_browser(start_kwargs, emit=emit, log_source='RESOLVER')
    token_capture = DiscordTokenCapture()
    try:
        await prime_browser_locale(browser, stealth_profile)
        if captcha_setup_url:
            if captcha_setup_kind == 'nonecap':
                from nonecap_extension import apply_nonecap_provision
                await apply_nonecap_provision(browser)
            else:
                emit('info', 'CAPTCHA', 'Applying NopeCHA API key to the extension')
                await browser.get(captcha_setup_url, timeout=60)
                await _sleep(2)
        emit('info', 'RESOLVER', f'Opening Discord login for {email}')
        page = await browser.get('https://discord.com/login', timeout=90)
        await apply_page_stealth(page, stealth_profile)
        await wait_for_selector(page, ['input[name="email"]', 'input[name="password"]'], timeout=90, step_name='Discord login form')
        await token_capture.start(page)
        outcome = await _attempt_discord_login(page, email, password, captcha_solver_enabled=captcha_solver_enabled)
        if outcome == 'success':
            new_token = await _wait_discord_token(token_capture, timeout=45)
            try:
                await token_capture.stop()
            except Exception:
                pass
            try:
                await browser.stop()
            except Exception:
                pass
            shutil.rmtree(profile_dir, ignore_errors=True)
            return {'success': True, 'email': email, 'token': new_token, 'old_token': old_token, 'password': password}
    except Exception:
        pass
    try:
        if outcome == 'password_reset':
            password = await _resolver_auto_password_reset(browser, page, email=email, mail_password=password, stealth_profile=stealth_profile, captcha_solver_enabled=captcha_solver_enabled)
            await wait_for_selector(page, ['input[name="email"]', 'input[name="password"]'], timeout=90, step_name='Discord login form after reset')
            await token_capture.start(page)
            outcome = await _attempt_discord_login(page, email, password, captcha_solver_enabled=captcha_solver_enabled)
            if outcome == 'password_reset':
                raise RuntimeError('Discord still requires password reset after auto-reset.')
            if outcome == 'success':
                new_token = await _wait_discord_token(token_capture, timeout=60)
                try:
                    await token_capture.stop()
                except Exception:
                    pass
                try:
                    await browser.stop()
                except Exception:
                    pass
                shutil.rmtree(profile_dir, ignore_errors=True)
                return {'success': True, 'email': email, 'token': new_token, 'old_token': old_token, 'password': password, 'password_auto_reset': True}
    except Exception:
        pass
    try:
        if outcome != 'new_location':
            raise RuntimeError('Discord login failed — expected new login location e-mail prompt.')
        emit('info', 'RESOLVER', 'New login location detected — opening Rambler mail')
        mail_page = await browser.get(RAMBLER_MAIL_HOME, timeout=90, new_tab=True)
        await apply_page_stealth(mail_page, stealth_profile)
        mail_page = await _rambler_login(browser, mail_page, email, password, stealth_profile)
        await _open_rambler_discord_verify_email(mail_page)
        if not await _wait_rambler_email_body(mail_page, timeout=25):
            raise RuntimeError('Discord verification email opened but message body did not load.')
        await _open_discord_ip_authorize(browser, mail_page, stealth_profile)
        emit('info', 'RESOLVER', 'IP authorize tab ready — continuing on first Discord tab')
        new_token, password = await _discord_login_after_ip_auth(browser, page, email=email, password=password, token_capture=token_capture, stealth_profile=stealth_profile, captcha_solver_enabled=captcha_solver_enabled)
        emit('success', 'RESOLVER', f'New token captured for {email}')
    except Exception:
        pass
    try:
        await token_capture.stop()
    except Exception:
        pass
    try:
        await browser.stop()
    except Exception:
        pass
    shutil.rmtree(profile_dir, ignore_errors=True)
    return {'success': True, 'email': email, 'token': new_token, 'old_token': old_token, 'password': password}

def run_resolver_batch(accounts: 'list[dict]', *, browser_name: 'str'='Brave', captcha_solver_enabled: 'bool'=True) -> 'int':
    total = len(accounts)
    if not total:
        emit('error', 'RESOLVER', 'No accounts to resolve.')
        print(json.dumps({'type': 'done', 'success': False, 'message': 'No accounts imported.'}), flush=True)
        return 1
    succeeded = 0
    for index, entry in enumerate(accounts, start=1):
        if should_stop():
            emit('warning', 'RESOLVER', 'Stopped by user.')
            print(json.dumps({'type': 'done', 'success': False, 'message': 'Stopped by user'}), flush=True)
            return 0
        email = str(entry.get('email') or '')
        print(json.dumps({'type': 'resolver_start', 'index': index, 'total': total, 'email': email}), flush=True)
        emit('info', 'RESOLVER', f'Account {index}/{total}: {email}')
        try:
            result = asyncio.run(resolve_account_async(entry, browser_name=browser_name, captcha_solver_enabled=captcha_solver_enabled))
            succeeded += 1
            print(json.dumps({'type': 'resolver_result', 'index': index, 'total': total, 'success': True, 'email': email, 'token': result.get('token'), 'old_token': result.get('old_token'), 'password': result.get('password'), 'password_auto_reset': bool(result.get('password_auto_reset'))}), flush=True)
        except SessionStopped:
            emit('warning', 'RESOLVER', 'Stopped by user.')
            print(json.dumps({'type': 'done', 'success': False, 'message': 'Stopped by user'}), flush=True)
        except DiscordPasswordResetRequired as error:
            message = str(error)
            emit('error', 'RESOLVER', f'{email}: {message}')
            print(json.dumps({'type': 'resolver_result', 'index': index, 'total': total, 'success': False, 'email': email, 'message': message, 'reason': 'password_reset'}), flush=True)
        except Exception as error:
            message = str(error)
            emit('error', 'RESOLVER', f'{email}: {message}')
            print(json.dumps({'type': 'resolver_result', 'index': index, 'total': total, 'success': False, 'email': email, 'message': message}), flush=True)
        continue
    emit('success', 'RESOLVER', f'Resolver finished — {succeeded}/{total} succeeded.')
    print(json.dumps({'type': 'done', 'success': True, 'resolved': succeeded, 'total': total}), flush=True)
    return 0

# WARNING: Decompyle incomplete
