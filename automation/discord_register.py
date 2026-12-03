import asyncio
import json
import os
import random
import string
import time
from session_control import should_stop
from ssl_bundle import install_urllib_ssl_bundle
install_urllib_ssl_bundle()

class SessionStopped(Exception):
    pass

def emit(level, source, message):
    print(json.dumps({'type': 'log', 'level': level, 'source': source, 'message': message}), flush=True)

def example_account():
    suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=6))
    return {'email': f'luna.test.{suffix}@example.com', 'display_name': f'Luna {suffix[:4].title()}', 'username': f'luna_{suffix}', 'password': f'Luna!{suffix}9A', 'birth_month': 'January', 'birth_day': '15', 'birth_year': '2000'}

_ACTIVE_BROWSER = None
_CACHED_VERIFY_TOKEN = ''

async def _sleep(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if should_stop():
            raise SessionStopped('Stopped by user')
        await asyncio.sleep(min(0.35, end - time.monotonic()))

def _check_stop():
    if should_stop():
        raise SessionStopped('Stopped by user')

async def wait_for_selector(page, selectors, timeout=90, step_name='element'):
    if isinstance(selectors, str):
        selectors = [selectors]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        for selector in selectors:
            try:
                element = await page.query_selector(selector)
            except Exception:
                element = None
            if not element:
                continue
            return element
        await _sleep(0.35)
    raise RuntimeError(f'Timed out waiting for {step_name}. Tried: {', '.join(selectors)}')

async def safe_click(element, description):
    if not element:
        raise RuntimeError(f'Missing element: {description}')
    try:
        await element.scroll_into_view()
    except Exception:
        pass
    try:
        await element.click()
    except Exception as error:
        message = str(error)
        if 'could not find position' in message.lower():
            raise RuntimeError(f'Could not interact with {description}. The page may still be loading or the layout changed.') from error
        raise RuntimeError(f'Click failed on {description}: {message}') from error

async def evaluate_js(page, script):
    try:
        result = await page.evaluate(script, await_promise=False, return_by_value=True)
    except Exception as error:
        return
    if isinstance(result, tuple):
        remote_object = result[0] if result else None
        return getattr(remote_object, 'value', None)
    return result

async def evaluate_js_bounded(page, script, timeout=12):
    try:
        return await asyncio.wait_for(evaluate_js(page, script), timeout=timeout)
    except asyncio.TimeoutError:
        emit('warning', 'DISCORD', 'Page script timed out (Discord may be busy or frozen)')

def _normalize_discord_token(raw):
    token = str(raw or '').strip().strip('"')
    if token and len(token) > 50:
        return token
    return ''

async def read_discord_token_from_page(page):
    storage_get = getattr(page, 'get_local_storage', None)
    if callable(storage_get):
        try:
            items = await asyncio.wait_for(storage_get(), timeout=12)
            if isinstance(items, dict):
                token = _normalize_discord_token(items.get('token'))
                if token:
                    return token
        except Exception:
            pass
    script = '\n    (() => {\n      try {\n        const t = localStorage.getItem(\'token\');\n        if (t && t.length > 20) return t.replace(/"/g, \'\');\n      } catch (e) {}\n      return \'\';\n    })()\n    '
    return _normalize_discord_token(await evaluate_js_bounded(page, script, timeout=10))

async def _open_verification_link_http_with_session(link, browser):
    """GET the verify link with the automation browser's cookies (anonymous HTTP always returns 200 but does not verify)."""

    import http.cookiejar
    import urllib.request
    from ssl_bundle import build_https_opener
    url = str(link or '').strip()
    if not url:
        return False
    jar = http.cookiejar.CookieJar()
    if browser is not None:
        try:
            cookies = await browser.cookies.get_all(requests_cookie_format=True)
            for cookie in cookies or []:
                jar.set_cookie(cookie)
        except Exception as error:
            emit('warning', 'LUNAMAIL', f'Could not read browser cookies for HTTP verify ({error})')
    def _fetch():
        opener = build_https_opener(urllib.request.HTTPCookieProcessor(jar))
        request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36', 'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8', 'Referer': 'https://discord.com/channels/@me'}, method='GET')
        with opener.open(request, timeout=75) as response:
            return int(getattr(response, 'status', 200) or 200)

    try:
        status = await asyncio.to_thread(_fetch)
    except Exception as error:
        emit('warning', 'LUNAMAIL', f'HTTP verification request failed ({error})')
        return False
    return status < 400

_DISCORD_NEEDS_EMAIL_VERIFY_SCRIPT = "\n(() => {\n  const text = (document.body && document.body.innerText) ? document.body.innerText : '';\n  const lower = text.toLowerCase();\n  if (!text) return false;\n  if (/verify (your )?email/i.test(text) && /resend|check your email|verify by email|confirmation email/i.test(lower)) {\n    return true;\n  }\n  if (/you need to verify your email/i.test(lower)) return true;\n  if (/email verification required/i.test(lower)) return true;\n  return false;\n})()\n"

async def discord_page_needs_email_verify(page):
    result = await evaluate_js_bounded(page, _DISCORD_NEEDS_EMAIL_VERIFY_SCRIPT, timeout=10)
    return bool(result)

async def _verify_discord_email_in_browser(page, browser, link, log_source):
    global _CACHED_VERIFY_TOKEN
    verify_page = page
    use_new_tab = _email_verify_uses_new_tab()
    if use_new_tab:
        if browser is not None:
            emit('info', log_source, 'Opening verification link in a new browser tab')
            try:
                verify_page = await asyncio.wait_for(browser.get(link, new_tab=True, timeout=90), timeout=100)
            except Exception as error:
                emit('warning', log_source, f'New-tab verify failed ({error}) — using same tab')
                verify_page = page
                await _safe_page_get(page, link, timeout=90)
        else:
            emit('info', log_source, 'Opening verification link in the same tab (no extra tab)')
            await _safe_page_get(page, link, timeout=90)
            verify_page = page
    await _wait_verify_tab_initial_load(verify_page, log_source=log_source)
    await wait_for_email_verification_page(verify_page, timeout=180, log_source=log_source)
    token = await read_discord_token_from_page(verify_page)
    if token:
        try:
            try:
                pass
            finally:
                _CACHED_VERIFY_TOKEN = token
        finally:
            if use_new_tab and verify_page is not page:
                hold = _email_verify_tab_hold_seconds()
                if hold > 0:
                    emit('info', log_source, f'Leaving verification tab open {int(hold)}s before closing')
                    await _sleep(hold)
                await _close_page_tab(verify_page)
            elif verify_page is page:
                hold = _email_verify_tab_hold_seconds()
                if hold > 0:
                    emit('info', log_source, f'Staying on verification result {int(hold)}s before continuing')
                    await _sleep(hold)
            page = verify_page
            await stabilize_discord_after_verify(page, browser)
            from browser_stealth import reduce_chrome_ui_noise
            await reduce_chrome_ui_noise(page)
            if not _CACHED_VERIFY_TOKEN:
                token = await read_discord_token_from_page(page)
                if token:
                    _CACHED_VERIFY_TOKEN = token
            if await discord_page_needs_email_verify(page):
                emit('warning', log_source, 'Discord still shows email verification after browser verify')
    return False

async def _activate_main_discord_tab(browser, preferred_page):
    if preferred_page:
        activate = getattr(preferred_page, 'activate', None)
        if callable(activate):
            try:
                await activate()
                return preferred_page
            except Exception:
                pass
    if not browser:
        return preferred_page
    for tab in list(getattr(browser, 'tabs', []) or []):
        if getattr(tab, 'closed', False):
            continue
        tab_url = str(getattr(tab, 'url', '') or '')
        if 'discord.com' in tab_url.lower():
            try:
                await tab.activate()
            except Exception:
                pass
            return tab
    return preferred_page

async def _safe_page_get(page, url, timeout=45):
    if not page:
        return
    get = getattr(page, 'get', None)
    if not callable(get):
        return
    try:
        await asyncio.wait_for(get(url, timeout=timeout), timeout=timeout + 5)
    except Exception as error:
        emit('warning', 'DISCORD', f'Navigation timed out or failed ({error})')

async def element_text(element):
    try:
        text = (element.text_all or element.text or '').strip()
        if text:
            return text
    except Exception:
        pass
    return ''

async def _fill_input(page, selector, value, label):
    emit('info', 'DISCORD', f'Entering {label}')
    element = await wait_for_selector(page, selector, step_name=label)
    await safe_click(element, label)
    try:
        await element.clear_input()
    except AttributeError:
        pass
    await element.send_keys(value)

async def close_open_dropdown(page):
    from truedriver.core.keys import SpecialKeys
    try:
        body = await page.query_selector('body')
        if body:
            await body.send_keys(SpecialKeys.ESCAPE)
            await _sleep(0.2)
            return
    except Exception:
        await evaluate_js(page, 'document.activeElement && document.activeElement.blur(); true')

async def open_birthday_dropdown(page, label):
    await close_open_dropdown(page)
    control = await wait_for_selector(page, [f'div[aria-label="{label}"]', f'[aria-label="{label}"]'], timeout=45, step_name=f'{label} dropdown')
    await safe_click(control, f'{label} dropdown')
    await _sleep(0.45)
    return control

async def list_options(page):
    try:
        return await page.query_selector_all('[role="option"]')
    except Exception:
        return []

async def scroll_open_list(page):
    scrolled = await evaluate_js(page, '\n        (() => {\n          const nodes = [\n            ...document.querySelectorAll(\'[role="listbox"]\'),\n            ...document.querySelectorAll(\'[class*="scroller"]\'),\n            ...document.querySelectorAll(\'[class*="list"]\'),\n            ...document.querySelectorAll(\'[id*="popout"]\'),\n          ];\n          let moved = false;\n          for (const el of nodes) {\n            if (el && el.scrollHeight > el.clientHeight + 2) {\n              el.scrollTop = Math.min(el.scrollTop + 160, el.scrollHeight);\n              moved = true;\n            }\n          }\n          return moved;\n        })()\n        ')
    try:
        from truedriver import cdp
        listbox = await page.query_selector('[role="listbox"]')
        if listbox:
            position = await listbox.get_position()
            if position:
                await page.send(cdp.input_.dispatch_mouse_event('mouseWheel', x=int(position.x + position.width / 2), y=int(position.y + min(position.height / 2, 80)), delta_x=0, delta_y=420))
                scrolled = True
    except Exception:
        pass
    return scrolled

async def pick_list_value(page, control, wanted, field_name):
    from truedriver.core.keys import SpecialKeys
    wanted = str(wanted).strip()
    emit('info', 'DISCORD', f'Selecting {field_name} {wanted}')
    for attempt in range(60):
        _check_stop()
        options = await list_options(page)
        for option in options:
            text = await element_text(option)
            if text != wanted:
                continue
            await safe_click(option, f'{field_name} option {wanted}')
            await _sleep(0.25)
            return True
        await scroll_open_list(page)
        try:
            await control.send_keys(SpecialKeys.ARROW_DOWN)
        except Exception:
            pass
        await _sleep(0.12)
    return False

async def pick_month(page, month_name):
    control = await open_birthday_dropdown(page, 'Month')
    if await pick_list_value(page, control, month_name, 'Month'):
        emit('success', 'DISCORD', f'Month set to {month_name}')
        return
    raise RuntimeError(f'Could not set Month to {month_name}.')

async def pick_day(page, day):
    day_str = str(int(day))
    control = await open_birthday_dropdown(page, 'Day')
    if await pick_list_value(page, control, day_str, 'Day'):
        emit('success', 'DISCORD', f'Day set to {day_str}')
        return
    raise RuntimeError(f'Could not set Day to {day_str}.')

async def pick_year(page, year):
    year_str = str(int(year))
    control = await open_birthday_dropdown(page, 'Year')
    if await pick_list_value(page, control, year_str, 'Year'):
        emit('success', 'DISCORD', f'Year set to {year_str}')
        return
    raise RuntimeError(f'Could not set Year to {year_str}.')

async def fill_birthday(page, account):
    await pick_month(page, account['birth_month'])
    await _sleep(0.35)
    await pick_day(page, account['birth_day'])
    await _sleep(0.35)
    await pick_year(page, account['birth_year'])

async def tos_state(page):
    return await evaluate_js(page, '\n        (() => {\n          const norm = (s) => (s || \'\').replace(/\\s+/g, \' \').trim();\n          const isTosText = (t) =>\n            /I have read and agree/i.test(t) ||\n            (/Terms of Service/i.test(t) && /Privacy Policy/i.test(t) && !/optional/i.test(t));\n          const isChecked = (el) => {\n            if (!el) return false;\n            if (el.checked) return true;\n            if (el.getAttribute(\'aria-checked\') === \'true\') return true;\n            const input = el.querySelector && el.querySelector(\'input[type="checkbox"]\');\n            return !!(input && input.checked);\n          };\n          let row = null;\n          for (const el of document.querySelectorAll(\'div, label, span, p, section\')) {\n            const t = norm(el.innerText);\n            if (!isTosText(t) || t.length > 240) continue;\n            if (!row || t.length < norm(row.innerText).length) row = el;\n          }\n          if (!row) return {checked: false, found: false};\n          let box = row.querySelector(\'[role="checkbox"]\') || row.querySelector(\'input[type="checkbox"]\');\n          if (!box) {\n            let parent = row.parentElement;\n            for (let i = 0; i < 6 && parent; i++) {\n              const pt = norm(parent.innerText);\n              if (/optional/i.test(pt) && /I have read/i.test(pt) && pt.length > 280) break;\n              box = parent.querySelector(\'[role="checkbox"]\') || parent.querySelector(\'input[type="checkbox"]\');\n              if (box) {\n                row = parent;\n                break;\n              }\n              parent = parent.parentElement;\n            }\n          }\n          if (!box) {\n            const rrow = row.getBoundingClientRect();\n            box = [...row.querySelectorAll(\'div, span\')].find((el) => {\n              const r = el.getBoundingClientRect();\n              return r.width >= 14 && r.width <= 32 && r.height >= 14 && r.height <= 32 && r.left < rrow.left + 70;\n            }) || null;\n          }\n          const rect = box ? box.getBoundingClientRect() : null;\n          return {\n            found: true,\n            checked: isChecked(box) || isChecked(row),\n            x: rect ? rect.x + rect.width / 2 : 0,\n            y: rect ? rect.y + rect.height / 2 : 0,\n            w: rect ? rect.width : 0,\n            h: rect ? rect.height : 0,\n            tag: box ? box.tagName : \'\',\n            role: box ? (box.getAttribute(\'role\') || \'\') : \'\',\n          };\n        })()\n        ') or {}

async def click_page_point(page, x, y):
    from truedriver import cdp
    x = float(x)
    y = float(y)
    await page.send(cdp.input_.dispatch_mouse_event('mouseMoved', x=x, y=y, pointer_type='mouse'))
    await _sleep(0.06)
    await page.send(cdp.input_.dispatch_mouse_event('mousePressed', x=x, y=y, button=cdp.input_.MouseButton('left'), buttons=1, click_count=1, pointer_type='mouse'))
    await _sleep(0.08)
    await page.send(cdp.input_.dispatch_mouse_event('mouseReleased', x=x, y=y, button=cdp.input_.MouseButton('left'), buttons=0, click_count=1, pointer_type='mouse'))

async def click_tos_square(page):
    clicked = await evaluate_js(page, '\n        (() => {\n          const norm = (s) => (s || \'\').replace(/\\s+/g, \' \').trim();\n          const isTosText = (t) =>\n            /I have read and agree/i.test(t) ||\n            (/Terms of Service/i.test(t) && /Privacy Policy/i.test(t) && !/optional/i.test(t));\n          let row = null;\n          for (const el of document.querySelectorAll(\'div, label, span, p, section\')) {\n            const t = norm(el.innerText);\n            if (!isTosText(t) || t.length > 240) continue;\n            if (!row || t.length < norm(row.innerText).length) row = el;\n          }\n          if (!row) return {ok: false, reason: \'row-missing\'};\n          let box = row.querySelector(\'[role="checkbox"]\') || row.querySelector(\'input[type="checkbox"]\');\n          if (!box) {\n            let parent = row.parentElement;\n            for (let i = 0; i < 6 && parent; i++) {\n              const pt = norm(parent.innerText);\n              if (/optional/i.test(pt) && /I have read/i.test(pt) && pt.length > 280) break;\n              box = parent.querySelector(\'[role="checkbox"]\') || parent.querySelector(\'input[type="checkbox"]\');\n              if (box) break;\n              parent = parent.parentElement;\n            }\n          }\n          if (!box) {\n            const rrow = row.getBoundingClientRect();\n            box = [...(row.parentElement || row).querySelectorAll(\'div, span\')].find((el) => {\n              const r = el.getBoundingClientRect();\n              return r.width >= 14 && r.width <= 32 && r.height >= 14 && r.height <= 32 && r.left < rrow.left + 70;\n            }) || null;\n          }\n          if (!box) return {ok: false, reason: \'box-missing\'};\n          box.scrollIntoView({block: \'center\'});\n          box.focus && box.focus();\n          box.click();\n          const r = box.getBoundingClientRect();\n          return {\n            ok: true,\n            x: r.x + r.width / 2,\n            y: r.y + r.height / 2,\n          };\n        })()\n        ') or {}
    if clicked.get('x') and clicked.get('y'):
        await click_page_point(page, clicked['x'], clicked['y'])
        await _sleep(0.2)
        return True
    boxes = []
    for selector in ('[role="checkbox"]', 'input[type="checkbox"]'):
        try:
            boxes = await page.query_selector_all(selector)
        except Exception:
            boxes = []
        if not boxes:
            continue
        target = boxes[-1]
        try:
            await target.scroll_into_view()
        except Exception:
            pass
        try:
            await target.mouse_click()
        except Exception:
            await target.click()
        await _sleep(0.2)
        return True
    return False

async def agree_terms(page):
    emit('info', 'DISCORD', 'Checking Terms of Service')
    state = await tos_state(page)
    if not state.get('found'):
        for _ in range(8):
            _check_stop()
            await _sleep(0.45)
            state = await tos_state(page)
            if state.get('found'):
                break
    if not state.get('found') or not state.get('x'):
        emit('info', 'DISCORD', 'Terms accepted by Create Account text — no checkbox to tick')
        return
    emit('info', 'DISCORD', 'Ticking Terms of Service')
    for attempt in range(4):
        _check_stop()
        state = await tos_state(page)
        if state.get('checked'):
            emit('success', 'DISCORD', 'Terms of Service ticked')
            return
        await click_tos_square(page)
        await _sleep(0.35)
        state = await tos_state(page)
        if state.get('checked'):
            emit('success', 'DISCORD', 'Terms of Service ticked')
            return
        if not state.get('x'):
            continue
        if state.get('y'):
            await click_page_point(page, state['x'], state['y'])
            await _sleep(0.35)
    state = await tos_state(page)
    if state.get('checked'):
        emit('success', 'DISCORD', 'Terms of Service ticked')
        return
    emit('warning', 'DISCORD', 'Could not tick Terms of Service — attempting submit anyway')

async def submit_form(page):
    emit('info', 'DISCORD', 'Submitting the form')
    submit = await wait_for_selector(page, ['button[type="submit"]', 'button[class*="lookFilled"]'], timeout=30, step_name='submit button')
    try:
        await safe_click(submit, 'submit button')
    except Exception as error:
        emit('warning', 'DISCORD', f'Submit click failed ({error}) — trying fallback')
    await _sleep(0.35)
    submitted = await evaluate_js(page, '\n        (() => {\n          const labels = /create account|continue|register/i;\n          const buttons = [...document.querySelectorAll(\'button[type="submit"], button\')];\n          const btn =\n            document.querySelector(\'button[type="submit"]\') ||\n            buttons.find((el) => labels.test((el.innerText || el.textContent || \'\').trim()));\n          if (!btn) return false;\n          try {\n            btn.disabled = false;\n            btn.removeAttribute(\'aria-disabled\');\n          } catch (e) {}\n          btn.click();\n          return true;\n        })()\n        ')
    if not submitted:
        await safe_click(submit, 'submit button (retry)')

_USERNAME_UNAVAILABLE_SCRIPT = '\n(() => {\n  const input = document.querySelector(\'input[name="username"]\');\n  if (!input) return { unavailable: false, message: \'\' };\n\n  const scanText = (node) => {\n    if (!node || node.nodeType !== 1) return \'\';\n    const tag = (node.tagName || \'\').toLowerCase();\n    if (tag === \'script\' || tag === \'style\') return \'\';\n    return (node.innerText || node.textContent || \'\').replace(/\\s+/g, \' \').trim();\n  };\n\n  const isUnavailableMessage = (text) =>\n    /username is unavailable/i.test(text) ||\n    (/username/i.test(text) && /unavailable/i.test(text) && /try adding/i.test(text));\n\n  const roots = [];\n  let root = input.closest(\'form\') || input.parentElement;\n  for (let i = 0; i < 8 && root; i++) {\n    roots.push(root);\n    root = root.parentElement;\n  }\n  if (!roots.length) roots.push(document.body);\n\n  for (const container of roots) {\n    for (const el of container.querySelectorAll(\'span, div, p, label, [role="alert"]\')) {\n      const text = scanText(el);\n      if (text && text.length < 220 && isUnavailableMessage(text)) {\n        return { unavailable: true, message: text };\n      }\n    }\n  }\n\n  for (const el of document.querySelectorAll(\'[role="alert"], [class*="error"], [class*="Error"]\')) {\n    const text = scanText(el);\n    if (text && isUnavailableMessage(text)) {\n      return { unavailable: true, message: text };\n    }\n  }\n\n  if (input.getAttribute(\'aria-invalid\') === \'true\') {\n    const describedBy = input.getAttribute(\'aria-describedby\') || \'\';\n    for (const id of describedBy.split(/\\s+/)) {\n      const node = document.getElementById(id);\n      const text = scanText(node);\n      if (text && isUnavailableMessage(text)) {\n        return { unavailable: true, message: text };\n      }\n    }\n  }\n\n  return { unavailable: false, message: \'\' };\n})()\n'
_EMAIL_REGISTERED_SCRIPT = '\n(() => {\n  const input = document.querySelector(\'input[name="email"]\');\n  if (!input) return { registered: false, message: \'\' };\n\n  const scanText = (node) => {\n    if (!node || node.nodeType !== 1) return \'\';\n    const tag = (node.tagName || \'\').toLowerCase();\n    if (tag === \'script\' || tag === \'style\') return \'\';\n    return (node.innerText || node.textContent || \'\').replace(/\\s+/g, \' \').trim();\n  };\n\n  const isEmailRegisteredMessage = (text) =>\n    /email.*already.*registered/i.test(text) ||\n    (/already registered/i.test(text) && /email/i.test(text)) ||\n    /email.*(is unavailable|is taken|in use)/i.test(text) ||\n    /that email.*(taken|registered|use)/i.test(text);\n\n  const roots = [];\n  let root = input.closest(\'form\') || input.parentElement;\n  for (let i = 0; i < 8 && root; i++) {\n    roots.push(root);\n    root = root.parentElement;\n  }\n  if (!roots.length) roots.push(document.body);\n\n  for (const container of roots) {\n    for (const el of container.querySelectorAll(\'span, div, p, label, [role="alert"]\')) {\n      const text = scanText(el);\n      if (text && text.length < 260 && isEmailRegisteredMessage(text)) {\n        return { registered: true, message: text };\n      }\n    }\n  }\n\n  for (const el of document.querySelectorAll(\'[role="alert"], [class*="error"], [class*="Error"]\')) {\n    const text = scanText(el);\n    if (text && isEmailRegisteredMessage(text)) {\n      return { registered: true, message: text };\n    }\n  }\n\n  if (input.getAttribute(\'aria-invalid\') === \'true\') {\n    const describedBy = input.getAttribute(\'aria-describedby\') || \'\';\n    for (const id of describedBy.split(/\\s+/)) {\n      const node = document.getElementById(id);\n      const text = scanText(node);\n      if (text && isEmailRegisteredMessage(text)) {\n        return { registered: true, message: text };\n      }\n    }\n  }\n\n  return { registered: false, message: \'\' };\n})()\n'

async def read_username_unavailable_error(page):
    result = await evaluate_js(page, _USERNAME_UNAVAILABLE_SCRIPT)
    if not isinstance(result, dict):
        return ''
    if result.get('unavailable'):
        return str(result.get('message') or 'Username is unavailable').strip()
    return ''

async def wait_for_username_unavailable(page, timeout=7):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        message = await read_username_unavailable_error(page)
        if message:
            return message
        await _sleep(0.35)
    return ''

async def read_email_already_registered_error(page):
    result = await evaluate_js(page, _EMAIL_REGISTERED_SCRIPT)
    if not isinstance(result, dict):
        return ''
    if result.get('registered'):
        return str(result.get('message') or 'Email is already registered').strip()
    return ''

async def wait_for_email_already_registered(page, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        message = await read_email_already_registered_error(page)
        if message:
            return message
        await _sleep(0.35)
    return ''

async def _nudge_email_field_validation(page):
    await evaluate_js(page, '\n        () => {\n          const input = document.querySelector(\'input[name="email"]\');\n          if (!input) return false;\n          input.dispatchEvent(new Event(\'input\', { bubbles: true }));\n          input.dispatchEvent(new Event(\'change\', { bubbles: true }));\n          input.dispatchEvent(new Event(\'blur\', { bubbles: true }));\n          return true;\n        }\n        ')

async def _nudge_username_field_validation(page):
    await evaluate_js(page, '\n        () => {\n          const input = document.querySelector(\'input[name="username"]\');\n          if (!input) return false;\n          input.dispatchEvent(new Event(\'input\', { bubbles: true }));\n          input.dispatchEvent(new Event(\'change\', { bubbles: true }));\n          input.dispatchEvent(new Event(\'blur\', { bubbles: true }));\n          return true;\n        }\n        ')

async def submit_form_with_username_retry(page, account, max_attempts=12, max_email_swaps=6):
    from account_builder import (can_swap_temp_email, make_username_variant, provision_swap_email)
    original = str(account.get('username') or '').strip()
    current = original
    email_swaps = 0
    for attempt in range(1, max_attempts + 1):
        _check_stop()
        await submit_form(page)
        email_error = await wait_for_email_already_registered(page, timeout=9)
        if email_error:
            if can_swap_temp_email(account) and email_swaps < max_email_swaps:
                email_swaps += 1
                try:
                    new_email = provision_swap_email(account, email_swaps)
                except RuntimeError as error:
                    raise RuntimeError(f'Could not create a new inbox after email was registered: {error}') from error
                account['email'] = new_email
                source_label = {'luna_mail': 'LUNA Mail', 'own_mail': 'own-domain mail', 'gmail_alias': 'Gmail alias'}.get(account.get('email_source'), 'CyberTemp')
                emit('warning', 'DISCORD', f'Email already registered — new {source_label} inbox: {new_email}')
                await _fill_input(page, 'input[name="email"]', new_email, 'email')
                await _nudge_email_field_validation(page)
                await _sleep(1.1)
                continue
            raise RuntimeError(f'Discord rejected the email{f' after {email_swaps} swap(s)' if email_swaps else ''}. Last error: {email_error}')
        error_message = await wait_for_username_unavailable(page, timeout=10)
        if not error_message:
            account['username'] = current
            if current != original:
                emit('success', 'DISCORD', f'Registered with username {current}')
            return
        if attempt >= max_attempts:
            raise RuntimeError(f'Discord rejected the username after {max_attempts} attempts. Last error: {error_message}')
        current = make_username_variant(original, attempt)
        emit('warning', 'DISCORD', f'Username unavailable — retrying as {current}')
        await _fill_input(page, 'input[name="username"]', current, 'username')
        await _nudge_username_field_validation(page)
        await _sleep(1.1)
        continue
    account['username'] = current

_CAPTCHA_VISIBLE_SCRIPT = '\n(() => {\n  const selectors = [\n    \'iframe[src*="hcaptcha"]\',\n    \'iframe[src*="recaptcha"]\',\n    \'iframe[src*="captcha"]\',\n    \'[data-hcaptcha-widget-id]\',\n    \'.h-captcha\',\n    \'#hcaptcha\',\n  ];\n  for (const sel of selectors) {\n    try {\n      if (document.querySelector(sel)) return true;\n    } catch (e) {}\n  }\n  for (const frame of document.querySelectorAll(\'iframe\')) {\n    const src = (frame.getAttribute(\'src\') || \'\').toLowerCase();\n    if (src.includes(\'hcaptcha\') || src.includes(\'recaptcha\') || src.includes(\'newassets.hcaptcha\')) {\n      const rect = frame.getBoundingClientRect();\n      if (rect.width > 40 && rect.height > 40) return true;\n    }\n  }\n  return false;\n})()\n'
_EMAIL_VERIFIED_SCRIPT = '\n(() => {\n  const href = (location.href || \'\').toLowerCase();\n  if (href.includes(\'verified=1\') || href.includes(\'verification=success\')) return true;\n\n  const text = (document.body && document.body.innerText) ? document.body.innerText : \'\';\n  if (/email verified/i.test(text)) return true;\n  if (/verification complete/i.test(text)) return true;\n  if (/you.?re verified/i.test(text)) return true;\n\n  try {\n    const token = localStorage.getItem(\'token\');\n    if (token && token.replace(/"/g, \'\').length > 50) return true;\n  } catch (e) {}\n\n  if (href.includes(\'discord.com/channels\') && document.readyState === \'complete\') {\n    try {\n      const token = localStorage.getItem(\'token\');\n      if (token && token.replace(/"/g, \'\').length > 50) return true;\n    } catch (e) {}\n  }\n\n  return false;\n})()\n'
_EMAIL_VERIFIED_UI_SCRIPT = "\n(() => {\n  const href = (location.href || '').toLowerCase();\n  if (href.includes('verified=1') || href.includes('verification=success')) return true;\n\n  const text = (document.body && document.body.innerText) ? document.body.innerText : '';\n  if (/email verified/i.test(text)) return true;\n  if (/verification complete/i.test(text)) return true;\n  if (/you.?re verified/i.test(text)) return true;\n  if (/successfully verified/i.test(text)) return true;\n  if (/your email has been verified/i.test(text)) return true;\n  return false;\n})()\n"

def _email_verify_tab_min_seconds():
    raw = os.environ.get('LUNA_EMAIL_VERIFY_TAB_MIN_SEC', '8').strip()
    try:
        value = float(raw)
    except ValueError:
        value = 8.0
    return max(3.0, min(value, 120.0))

def _email_verify_tab_hold_seconds():
    raw = os.environ.get('LUNA_EMAIL_VERIFY_TAB_HOLD_SEC', '5').strip()
    try:
        value = float(raw)
    except ValueError:
        value = 5.0
    return max(0.0, min(value, 60.0))

def _email_verify_uses_new_tab():
    '''Extra Chrome tabs while loading verify links often freeze; same-tab is the default.'''

    return os.environ.get('LUNA_EMAIL_VERIFY_NEW_TAB', '').strip().lower() in ('1', 'true', 'yes', 'on')

async def _wait_verify_tab_initial_load(page, timeout=45, log_source='LUNAMAIL'):
    '''Give the verification tab time to load before we decide success/failure.'''

    emit('info', log_source, 'Waiting for verification page to load')
    await _sleep(2.5)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        ready = await evaluate_js_bounded(page, "\n            (() => {\n              if (document.readyState !== 'complete') return false;\n              const href = (location.href || '').toLowerCase();\n              if (href === 'about:blank') return false;\n              const text = ((document.body && document.body.innerText) || '').trim();\n              return text.length > 20 || href.includes('discord.com') || href.includes('click.discord.com');\n            })()\n            ", timeout=8)
        if ready:
            await _sleep(1.5)
            return
        await _sleep(0.75)
    emit('warning', log_source, 'Verification page still loading slowly — continuing anyway')

def _is_verification_landing_url(url):
    value = str(url or '').lower()
    return any((marker in value for marker in ('click.discord.com', '/verify', 'email-verification', 'verification')))

async def captcha_challenge_visible(page):
    result = await evaluate_js(page, _CAPTCHA_VISIBLE_SCRIPT)
    return bool(result)

def _captcha_loop_limits():
    try:
        max_loops = int(os.environ.get('LUNA_CAPTCHA_LOOP_MAX', '2'))
    except ValueError:
        max_loops = 2
    max_loops = max(1, min(max_loops, 8))
    try:
        clear_hold = float(os.environ.get('LUNA_CAPTCHA_CLEAR_HOLD', '4'))
    except ValueError:
        clear_hold = 4.0
    clear_hold = max(2.0, min(clear_hold, 30.0))
    return max_loops, clear_hold

async def wait_for_captcha_cleared(page, *, context='registration', timeout=420):
    '''
    Wait for hCaptcha to disappear. NopeCHA / NoneCap extensions solve passively in the browser.
    Detects solve loops (captcha returns right after clearing) — common when Discord flags automation.
    '''

    # The challenge can render a few seconds after submit; give it a grace
    # window before deciding there is no captcha (otherwise the run proceeds
    # unsolved and produces no token).
    appeared = False
    grace_deadline = time.monotonic() + 6
    while time.monotonic() < grace_deadline:
        if await captcha_challenge_visible(page):
            appeared = True
            break
        await _sleep(0.5)
    if not appeared:
        return
    max_loops, clear_hold = _captcha_loop_limits()
    emit('info', 'CAPTCHA', f'hCaptcha shown during {context} — waiting for solver (up to {int(timeout // 60)} min)')
    deadline = time.monotonic() + timeout
    started = time.monotonic()
    last_hint = 0.0
    captcha_loops = 0
    hidden_since = None
    while time.monotonic() < deadline:
        _check_stop()
        visible = await captcha_challenge_visible(page)
        now = time.monotonic()
        if not visible:
            if hidden_since is None:
                hidden_since = now
            elif now - hidden_since >= clear_hold:
                emit('success', 'CAPTCHA', f'hCaptcha cleared ({context})')
                await _sleep(0.75)
                return
        elif hidden_since is not None:
            captcha_loops += 1
            hidden_since = None
            emit('warning', 'CAPTCHA', f'hCaptcha reappeared after a solve ({captcha_loops}/{max_loops}) — Discord may be rejecting this browser session.')
            if captcha_loops >= max_loops:
                raise RuntimeError(f'hCaptcha loop detected during {context} (challenge keeps returning after solve). Discord is likely flagging this automated Chrome session — not just the solver. Try a residential proxy, wait 30ΓÇô60+ minutes between signups, disable the captcha extension and solve once manually, use API registration mode, or set LUNA_CHROME_SOFTWARE_GL=0 (hardware GPU is default). If TrueDriver fails to launch, set LUNA_ENABLE_AUTOMATION=1 as a last resort.')
        elapsed = now - started
        if elapsed - last_hint >= 90:
            last_hint = elapsed
            emit('warning', 'CAPTCHA', 'Still on hCaptcha — common causes: same home IP as prior signup (use a residential proxy), solver balance/outage (NopeCHA or NoneCap), or Discord raised difficulty after your first account. Try waiting 30ΓÇô60+ minutes between runs without a proxy.')
        await _sleep(1.5)
    raise RuntimeError(f'hCaptcha did not finish within {int(timeout)}s ({context}). Use a fresh residential proxy, enable wait between tasks, check NopeCHA credits, or solve manually in the open browser.')

async def email_verification_complete(page):
    result = await evaluate_js_bounded(page, _EMAIL_VERIFIED_SCRIPT, timeout=10)
    return bool(result)

async def email_verified_ui_visible(page):
    result = await evaluate_js_bounded(page, _EMAIL_VERIFIED_UI_SCRIPT, timeout=10)
    return bool(result)

async def should_defer_channels_redirect(page):
    try:
        current = await evaluate_js(page, 'location.href')
    except Exception:
        current = ''
    if _is_verification_landing_url(current):
        return True
    if await captcha_challenge_visible(page):
        return True
    return False

_DISMISS_ONBOARDING_SCRIPT = '\n(() => {\n  const labels = [\'skip for now\', \'skip\', \'not now\', \'later\', \'maybe later\', \'continue to discord\'];\n  const buttons = Array.from(document.querySelectorAll(\'button,[role="button"],a[role="button"]\'));\n  const bodyText = ((document.body && document.body.innerText) || \'\').toLowerCase();\n  if (bodyText.includes(\'create your first discord server\') || bodyText.includes(\'create a server\')) {\n    for (const el of document.querySelectorAll(\'button,a,div[role="button"],span[role="button"]\')) {\n      const text = (el.innerText || el.textContent || \'\').trim().toLowerCase();\n      if (text.includes(\'have an invite already\') || text.includes(\'join a server\')) {\n        el.click();\n        return true;\n      }\n    }\n    for (const btn of buttons) {\n      const text = (btn.innerText || btn.textContent || \'\').trim().toLowerCase();\n      if (text && (text === \'skip\' || text.includes(\'skip\'))) {\n        btn.click();\n        return true;\n      }\n    }\n  }\n  for (const btn of buttons) {\n    const text = (btn.innerText || btn.textContent || \'\').trim().toLowerCase();\n    if (!text) continue;\n    if (labels.some((label) => text === label || text.includes(label))) {\n      btn.click();\n      return true;\n    }\n  }\n  const close = document.querySelector(\'[aria-label="Close"],[aria-label="close"]\');\n  if (close) {\n    close.click();\n    return true;\n  }\n  return false;\n})()\n'

async def _close_page_tab(page):
    if not page:
        return
    for method_name in ('close', 'close_tab'):
        method = getattr(page, method_name, None)
        if not callable(method):
            continue
        try:
            await method()
        except Exception:
            continue
        return

def _discord_hard_refresh_enabled():
    return os.environ.get('LUNA_DISCORD_HARD_REFRESH', '').strip().lower() in ('1', 'true', 'yes', 'on')

async def stabilize_discord_after_verify(page, browser=None):
    '''Focus the registration tab and read the session without reloading the full Discord client.'''

    page = await _activate_main_discord_tab(browser, page)
    emit('info', 'DISCORD', 'Email verified — reading session (avoiding extra Discord reloads that can freeze Chrome)')
    await _sleep(3)
    from server_join import dismiss_post_verify_modals
    await dismiss_post_verify_modals(page, attempts=5)
    for _ in range(10):
        _check_stop()
        if await read_discord_token_from_page(page):
            return
        await _sleep(1.5)
    if not _discord_hard_refresh_enabled():
        return
    emit('warning', 'DISCORD', 'LUNA_DISCORD_HARD_REFRESH=1 — forcing Discord reload')
    reload = getattr(page, 'reload', None)
    if callable(reload):
        try:
            await asyncio.wait_for(reload(ignore_cache=True), timeout=40)
            await _sleep(3)
        except Exception:
            pass
    await _safe_page_get(page, 'https://discord.com/app', timeout=50)
    await _sleep(2)
    for _ in range(6):
        _check_stop()
        if await evaluate_js_bounded(page, _DISMISS_ONBOARDING_SCRIPT, timeout=8):
            emit('info', 'DISCORD', 'Dismissed Discord onboarding prompt')
            await _sleep(1.5)
        await _sleep(1.2)

async def wait_for_email_verification_page(page, timeout=180, log_source='LUNAMAIL'):
    min_dwell = _email_verify_tab_min_seconds()
    emit('info', log_source, f'Waiting for email verification (min {int(min_dwell)}s on tab, including captcha if shown)')
    deadline = time.monotonic() + timeout
    started = time.monotonic()
    captcha_logged = False
    ui_seen_at = 0.0
    while time.monotonic() < deadline:
        _check_stop()
        elapsed = time.monotonic() - started
        if await email_verified_ui_visible(page):
            if not ui_seen_at:
                ui_seen_at = time.monotonic()
                emit('info', log_source, 'Email verified message visible on verification tab')
            if elapsed >= min_dwell:
                emit('success', log_source, 'Email verification completed')
                await _sleep(2)
                return True
                if ui_seen_at:
                    ui_seen_at = 0.0
        if elapsed >= min_dwell:
            if await email_verification_complete(page):
                emit('success', log_source, 'Email verification completed (session ready)')
                await _sleep(2)
                return True
        if await captcha_challenge_visible(page):
            if not captcha_logged:
                emit('info', 'CAPTCHA', 'Captcha on verification page — waiting for extension solver (NopeCHA / NoneCap)')
                captcha_logged = True
            await _sleep(2.5)
            continue
        if captcha_logged:
            emit('info', 'CAPTCHA', 'Captcha cleared — finishing verification')
            captcha_logged = False
        await _sleep(1.5)
    emit('warning', log_source, 'Timed out waiting for email verification to finish')
    return False

async def extract_discord_token(page):
    script = '\n    (() => {\n      try {\n        const direct = localStorage.getItem(\'token\');\n        if (direct && direct.length > 20) return direct.replace(/"/g, \'\');\n      } catch (e) {}\n      try {\n        const iframe = document.createElement(\'iframe\');\n        iframe.style.display = \'none\';\n        document.body.appendChild(iframe);\n        const token = iframe.contentWindow.localStorage.getItem(\'token\');\n        iframe.remove();\n        if (token && token.length > 20) return token.replace(/"/g, \'\');\n      } catch (e) {}\n      try {\n        let found = \'\';\n        const chunks = window.webpackChunkdiscord_app || window.webpackChunkdiscord_app_push;\n        if (chunks && chunks.push) {\n          chunks.push([\n            [\'\'],\n            {},\n            (req) => {\n              for (const id of Object.keys(req.c || {})) {\n                const mod = req.c[id]?.exports;\n                if (!mod) continue;\n                if (typeof mod.getToken === \'function\') {\n                  found = mod.getToken() || found;\n                }\n                if (mod.default && typeof mod.default.getToken === \'function\') {\n                  found = mod.default.getToken() || found;\n                }\n              }\n            },\n          ]);\n        }\n        if (found && found.length > 20) return found.replace(/"/g, \'\');\n      } catch (e) {}\n      return \'\';\n    })()\n    '
    token = await evaluate_js_bounded(page, script, timeout=15)
    return str(token or '').strip().strip('"')

async def capture_discord_token(page, timeout=120, token_capture=None):
    global _CACHED_VERIFY_TOKEN
    emit('info', 'DISCORD', 'Waiting for Discord token (network + storage — not forcing channels/@me)')
    if _CACHED_VERIFY_TOKEN:
        emit('success', 'DISCORD', 'Discord token captured')
        return _CACHED_VERIFY_TOKEN
    deadline = time.monotonic() + timeout
    webpack_attempts = 0
    while time.monotonic() < deadline:
        _check_stop()
        token = ''
        if token_capture and getattr(token_capture, 'token', ''):
            token = str(token_capture.token).strip()
        if not token:
            token = await read_discord_token_from_page(page)
        if not token:
            if webpack_attempts < 4:
                webpack_attempts += 1
                token = await extract_discord_token(page)
        if token and len(token) > 50:
            emit('success', 'DISCORD', 'Discord token captured')
            _CACHED_VERIFY_TOKEN = token
            return token
        if token_capture:
            await token_capture.wait_for_value(timeout=0.4)
        await _sleep(2.0)
    emit('warning', 'DISCORD', 'Discord token was not captured')
    return ''

async def verify_discord_email(page, email_address, email_source='luna_mail', verify_method='browser'):
    global _CACHED_VERIFY_TOKEN
    if email_source == 'cybertemp':
        from cybertemp_client import get_latest_message
        log_source = 'CYBERTEMP'
    elif email_source == 'own_mail':
        from own_domain_mail import get_latest_message
        log_source = 'OWNMAIL'
    elif email_source == 'gmail_alias':
        from gmail_alias_mail import get_latest_message
        log_source = 'GMAIL'
    else:
        from luna_mail import get_latest_message
        log_source = 'LUNAMAIL'
    browser = _ACTIVE_BROWSER
    if browser is None:
        browser = getattr(page, 'browser', None)
    method = str(verify_method or 'browser').strip().lower()
    if method not in ('browser', 'http'):
        method = 'browser'
    emit('info', log_source, 'Waiting for Discord verification email')
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        _check_stop()
        message = await asyncio.to_thread(get_latest_message, email_address)
        if message:
            link = message.get('verificationLink')
            if link:
                if method == 'http':
                    emit('info', log_source, 'Verifying email via HTTP (browser session cookies)')
                    if await _open_verification_link_http_with_session(link, browser):
                        await stabilize_discord_after_verify(page, browser)
                        token = await read_discord_token_from_page(page)
                        if token:
                            _CACHED_VERIFY_TOKEN = token
                        if not await discord_page_needs_email_verify(page):
                            emit('success', log_source, 'Email verified via HTTP')
                            return True
                        emit('warning', log_source, 'HTTP verify did not clear Discord — opening verification link in browser')
                    else:
                        emit('warning', log_source, 'HTTP verify request failed — opening verification link in browser')
                return await _verify_discord_email_in_browser(page, browser, link, log_source)
        await _sleep(4)
    emit('warning', log_source, 'No verification email received in time')
    return False

def _registration_extension_launch(*, captcha_solver_enabled):
    from extension_load import merge_extension_browser_args
    paths = []
    captcha_setup_url = ''
    captcha_setup_kind = ''
    if captcha_solver_enabled:
        from captcha_provider import uses_nonecap_extension, uses_nopecha_extension
        if uses_nopecha_extension():
            from nopecha_extension import prepare_nopecha_for_browser
            ext_path, captcha_setup_url = prepare_nopecha_for_browser()
            paths.append(ext_path)
            captcha_setup_kind = 'nopecha'
            emit('info', 'CAPTCHA', 'NopeCHA extension will load with the registration browser')
        elif uses_nonecap_extension():
            from nonecap_extension import prepare_nonecap_for_browser
            ext_path, captcha_setup_url = prepare_nonecap_for_browser()
            paths.append(ext_path)
            captcha_setup_kind = 'nonecap'
            emit('info', 'CAPTCHA', 'NoneCap extension will load with the registration browser')
        else:
            emit('warning', 'CAPTCHA', 'Unknown captcha provider — extension not loaded')
    return merge_extension_browser_args(paths), captcha_setup_url, captcha_setup_kind

async def run_registration_async(account, browser_name='Brave', headless=False, verify_email=False, email_verify_method='browser', phone_verification=False, phone_country='US', save_fingerprint=False, humanize_profile_pic=False, profile_pics_folder='', task_index=1, task_count=1, captcha_solver_enabled=False, proxy=None, join_servers_enabled=False, server_invite_link=''):
    global _CACHED_VERIFY_TOKEN, _ACTIVE_BROWSER
    _CACHED_VERIFY_TOKEN = ''
    from luna_runtime import find_browser_executable
    engine = 'Brave' if browser_name == 'Brave' else 'Chromium'
    executable = find_browser_executable(engine)
    if not executable:
        label = 'Brave' if engine == 'Brave' else 'Chrome'
        raise RuntimeError(f'{label} was not found. Install the browser, then try again.')
    from generation_events import count_registration_steps, emit_task_progress
    steps_total = count_registration_steps(account, verify_email, phone_verification, humanize_profile_pic, profile_pics_folder, join_servers=join_servers_enabled)
    progress_step = 0
    def progress(label):
        nonlocal progress_step
        progress_step += 1
        emit_task_progress(task_index, task_count, progress_step, steps_total, label)

    label = 'Brave' if engine == 'Brave' else 'Chrome'
    emit('info', 'DISCORD', f'Opening {label}')
    if account.get('email_source') == 'luna_mail':
        emit('info', 'DISCORD', f'Using LUNA Mail: {account['email']}')
    elif account.get('email_source') == 'cybertemp':
        emit('info', 'DISCORD', f'Using CyberTemp: {account['email']}')
    elif account.get('email_source') == 'own_mail':
        emit('info', 'DISCORD', f'Using own-domain mail: {account['email']}')
    elif account.get('email_source') == 'gmail_alias':
        emit('info', 'DISCORD', f'Using Gmail alias: {account['email']}')
    else:
        emit('info', 'DISCORD', f'Email: {account['email']}')
    browser_args, captcha_setup_url, captcha_setup_kind = _registration_extension_launch(captcha_solver_enabled=captcha_solver_enabled)
    import tempfile
    profile_dir = tempfile.mkdtemp(prefix=f'luna-task-{task_index}-')
    emit('info', 'DISCORD', f'Task {task_index}: launching {label} browser')
    start_kwargs = {'headless': headless, 'browser_executable_path': executable, 'browser_args': browser_args or None, 'user_data_dir': profile_dir}
    proxy_forwarder = None
    if proxy:
        from proxy_config import normalize_proxy, proxy_log_label
        from luna_proxy_auth import (chrome_proxy_bypass_arg, chrome_proxy_extra_args, resolve_chrome_proxy)
        norm = normalize_proxy(proxy) if not isinstance(proxy, dict) else proxy
        if isinstance(norm, dict):
            norm, proxy_forwarder = resolve_chrome_proxy(norm)
            start_kwargs['proxy'] = norm
            proxy = norm
            browser_args = list(browser_args or [])
            using_relay = proxy_forwarder is not None
            for extra in chrome_proxy_bypass_arg(), *chrome_proxy_extra_args(using_local_relay=using_relay):
                if extra not in browser_args:
                    browser_args.append(extra)
            start_kwargs['browser_args'] = browser_args or None
            emit('info', 'PROXY', f'Chrome proxy: {proxy_log_label(norm)}')
        elif norm:
            start_kwargs['proxy'] = norm
            emit('warning', 'PROXY', f'Proxy line not fully parsed: {str(norm)[:80]}')
    from browser_stealth import (apply_page_stealth, enrich_truedriver_start_kwargs, prime_browser_locale, start_truedriver_browser, stealth_log_line)
    stealth_profile = enrich_truedriver_start_kwargs(start_kwargs, executable)
    if stealth_profile:
        emit('info', 'STEALTH', stealth_log_line())
    browser = await start_truedriver_browser(start_kwargs, emit=emit, log_source='DISCORD')
    _ACTIVE_BROWSER = browser
    try:
        await prime_browser_locale(browser, stealth_profile)
        if proxy:
            if not proxy_forwarder:
                from luna_proxy_auth import ensure_luna_proxy_auth
                await ensure_luna_proxy_auth(browser)
        skip_browser_probe = os.environ.get('LUNA_SKIP_BROWSER_PROXY_PROBE', '1').strip().lower() not in ('0', 'false', 'no', 'off')
        if proxy:
            if not skip_browser_probe:
                from luna_proxy_auth import probe_browser_proxy
                await probe_browser_proxy(browser)
            elif proxy:
                emit('info', 'PROXY', 'Skipping in-browser ipify probe (preflight already OK — faster startup)')
        if captcha_setup_url:
            if captcha_setup_kind == 'nonecap':
                from nonecap_extension import apply_nonecap_provision
                await apply_nonecap_provision(browser)
            else:
                emit('info', 'CAPTCHA', 'Applying NopeCHA API key to the extension')
                await browser.get(captcha_setup_url, timeout=60)
                await _sleep(2)
        from luna_proxy_auth import open_discord_register
        if os.environ.get('LUNA_DISCORD_REGISTER_WARMUP', '1').strip().lower() not in ('0', 'false', 'no', 'off'):
            emit('info', 'DISCORD', 'Warming up on discord.com before register…')
        try:
            warmup_page = await browser.get('https://discord.com/', timeout=75)
            await apply_page_stealth(warmup_page, stealth_profile)
            await _sleep(random.uniform(3.0, 5.5))
        except Exception as warmup_error:
            emit('warning', 'DISCORD', f'Register warmup skipped: {warmup_error}')
    except Exception:
        pass
    try:
        page = await open_discord_register(browser)
        await apply_page_stealth(page, stealth_profile)
        emit('info', 'DISCORD', 'Waiting for Discord register page')
        await wait_for_selector(page, ['input[name="email"]', 'form input[name="email"]'], timeout=90, step_name='registration form')
        await _sleep(1)
        progress('Opening Discord register page')
        emit('info', 'DISCORD', 'Filling the form')
        progress('Filling registration form')
        await _fill_input(page, 'input[name="email"]', account['email'], 'email')
        display = await page.query_selector('input[name="global_name"]')
        if display:
            await safe_click(display, 'display name')
        try:
            await display.clear_input()
        except AttributeError:
            pass
    except Exception:
        pass
    await _fill_input(page, 'input[name="username"]', account['username'], 'username')
    await _fill_input(page, 'input[name="password"]', account['password'], 'password')
    emit('info', 'DISCORD', 'Setting date of birth')
    await fill_birthday(page, account)
    await _sleep(0.5)
    await agree_terms(page)
    await _sleep(0.4)
    fingerprint_capture = None
    capture_fingerprint = save_fingerprint
    from token_capture import DiscordTokenCapture
    token_capture = DiscordTokenCapture()
    await token_capture.start(page)
    if capture_fingerprint:
        from fingerprint_capture import FingerprintCapture
        fingerprint_capture = FingerprintCapture()
        await fingerprint_capture.start(page)
        emit('info', 'DISCORD', 'Listening for x-fingerprint on Discord requests')
    await submit_form_with_username_retry(page, account)
    await wait_for_captcha_cleared(page, context='registration submit', timeout=420)
    await _sleep(2)
    from browser_stealth import reduce_chrome_ui_noise
    await reduce_chrome_ui_noise(page)
    progress('Submitting registration')
    early_token = await token_capture.wait_for_value(timeout=12)
    if early_token:
        _CACHED_VERIFY_TOKEN = early_token
        emit('info', 'DISCORD', 'Session token seen from Discord API traffic')
    captured_fingerprint = ''
    if fingerprint_capture:
        captured_fingerprint = await fingerprint_capture.wait_for_value(timeout=15) or ''
        await fingerprint_capture.stop()
        emit('info', 'DISCORD', 'Stopped fingerprint listener before Discord client load')
    if verify_email and account.get('email_source') in ('luna_mail', 'cybertemp', 'own_mail', 'gmail_alias'):
        progress('Verifying email')
        await verify_discord_email(page, account['email'], email_source=account.get('email_source'), verify_method=email_verify_method)
    invite_link = str(server_invite_link or '').strip()
    if join_servers_enabled and invite_link:
        progress('Joining server (before phone verify)')
        from server_join import join_discord_server_pre_phone
        await join_discord_server_pre_phone(page, invite_link)
    if phone_verification:
        progress('Verifying phone number')
        from phone_verify import run_phone_verification
        await run_phone_verification(page, account, country=phone_country)
    if join_servers_enabled and invite_link and phone_verification:
        progress('Joining server (after phone verify)')
        from server_join import join_discord_server_post_phone
        await join_discord_server_post_phone(page, invite_link)
    progress('Capturing account token')
    account['token'] = await capture_discord_token(page, token_capture=token_capture)
    account['status'] = 'valid' if account.get('token') else 'pending'
    await token_capture.stop()
    if fingerprint_capture:
        account['fingerprint'] = captured_fingerprint or ''
        if account['fingerprint']:
            if save_fingerprint:
                emit('success', 'DISCORD', 'Captured x-fingerprint for output log')
            else:
                emit('success', 'DISCORD', 'Captured x-fingerprint for profile humanization')
        else:
            emit('warning', 'DISCORD', 'No x-fingerprint was captured this run')
    if humanize_profile_pic:
        progress('Uploading profile picture')
        from profile_avatar_ui import apply_profile_avatar_if_enabled
    progress('Finishing account setup')
    emit('success', 'DISCORD', 'Registration flow finished. Check the browser for captcha or next steps.')
    emit('info', 'DISCORD', 'Leaving the browser open for 20 seconds')
    try:
        try:
            try:
                try:
                    try:
                        try:
                            try:
                                await _sleep(20)
                            except SessionStopped:
                                emit('warning', 'DISCORD', 'Stopped by user. Closing browser.')
                                raise
                            except Exception as error:
                                emit('error', 'DISCORD', f'Failed: {error}')
                                emit('info', 'DISCORD', 'Browser stays open for 45 seconds so you can inspect the page')
                                await _sleep(45)
                                raise
                        except:
                            from luna_proxy_auth import stop_local_proxy_forward
                            stop_local_proxy_forward(proxy_forwarder)
                    except SessionStopped:
                        emit('warning', 'DISCORD', 'Stopped by user. Closing browser.')
                        raise
                    except Exception as error:
                        emit('error', 'DISCORD', f'Failed: {error}')
                        emit('info', 'DISCORD', 'Browser stays open for 45 seconds so you can inspect the page')
                        await _sleep(45)
                        raise
                except:
                    from luna_proxy_auth import stop_local_proxy_forward
                    stop_local_proxy_forward(proxy_forwarder)
            except SessionStopped:
                emit('warning', 'DISCORD', 'Stopped by user. Closing browser.')
                raise
            except Exception as error:
                emit('error', 'DISCORD', f'Failed: {error}')
                emit('info', 'DISCORD', 'Browser stays open for 45 seconds so you can inspect the page')
                await _sleep(45)
                raise
        except:
            from luna_proxy_auth import stop_local_proxy_forward
            stop_local_proxy_forward(proxy_forwarder)
    except Exception:
        pass
    _ACTIVE_BROWSER = None
    if proxy_forwarder:
        from luna_proxy_auth import stop_local_proxy_forward
        stop_local_proxy_forward(proxy_forwarder)
    try:
        await browser.stop()
    except Exception:
        return
    return account

async def stop_active_browser():
    global _ACTIVE_BROWSER
    browser = _ACTIVE_BROWSER
    if browser:
        try:
            await browser.stop()
        except Exception:
            pass
        _ACTIVE_BROWSER = None

def run_registration(account=None, browser_name='Brave', headless=False, verify_email=False, email_verify_method='browser', phone_verification=False, phone_country='US', save_fingerprint=False, humanize_profile_pic=False, profile_pics_folder='', task_index=1, task_count=1, captcha_solver_enabled=False, proxy=None, registration_method='browser', phone_verify_use_proxy=True, join_servers_enabled=False, server_invite_link=''):
    from captcha_provider import normalize_registration_method, registration_uses_browser
    method = normalize_registration_method(registration_method)
    if not registration_uses_browser(method):
        from discord_register_api import run_api_registration
        return run_api_registration(account=account, proxy=proxy, captcha_solver_enabled=captcha_solver_enabled, verify_email=verify_email, phone_verification=phone_verification, phone_country=phone_country, save_fingerprint=save_fingerprint, humanize_profile_pic=humanize_profile_pic, profile_pics_folder=profile_pics_folder, task_index=task_index, task_count=task_count, browser_name=browser_name, phone_verify_use_proxy=phone_verify_use_proxy, join_servers_enabled=join_servers_enabled, server_invite_link=server_invite_link)
    account = account or example_account()
    return asyncio.run(run_registration_async(account, browser_name=browser_name, headless=headless, verify_email=verify_email, email_verify_method=email_verify_method, phone_verification=phone_verification, phone_country=phone_country, save_fingerprint=save_fingerprint, humanize_profile_pic=humanize_profile_pic, profile_pics_folder=profile_pics_folder, task_index=task_index, task_count=task_count, captcha_solver_enabled=captcha_solver_enabled, proxy=proxy, join_servers_enabled=join_servers_enabled, server_invite_link=server_invite_link))

# WARNING: Decompyle incomplete
