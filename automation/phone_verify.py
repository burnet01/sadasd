import asyncio
import json
import random
import time
from session_control import should_stop
from sms_provider import (SMS_WAIT_TIMEOUT_SECONDS, active_phone_provider, cancel_order, complete_order, provider_error_type, provider_log_source, purchase_discord_number, wait_for_sms_code)
PHONE_NUMBER_MAX_ATTEMPTS = 5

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

async def wait_for_selector(page, selectors, timeout=90, step_name='element'):
    from discord_register import wait_for_selector as wait_sel
    return await wait_sel(page, selectors, timeout=timeout, step_name=step_name)

async def page_text(page):
    text = await evaluate_js(page, "document.body ? document.body.innerText : ''")
    return str(text or '')

_PHONE_NUMBER_MODAL_SCRIPT = '\n(() => {\n  const bodyText = (document.body && document.body.innerText) ? document.body.innerText : \'\';\n  const lower = bodyText.toLowerCase();\n  const hasTitle = lower.includes(\'enter a phone number\');\n  const hasSmsHint =\n    lower.includes(\'text message\') &&\n    lower.includes(\'verification code\');\n  if (!hasTitle && !hasSmsHint) return false;\n\n  const isVisible = (el) => !!(el && (el.offsetParent || el.getClientRects().length));\n\n  for (const el of document.querySelectorAll(\'input\')) {\n    if (!isVisible(el)) continue;\n    const type = (el.type || \'\').toLowerCase();\n    const name = (el.name || \'\').toLowerCase();\n    const aria = (el.getAttribute(\'aria-label\') || \'\').toLowerCase();\n    const placeholder = (el.placeholder || \'\').toLowerCase();\n    if (type === \'tel\' || name.includes(\'phone\') || aria.includes(\'phone\') || placeholder.includes(\'phone\')) {\n      return true;\n    }\n  }\n\n  if (hasTitle) {\n    for (const el of document.querySelectorAll(\'input[type="text"], input[type="number"], input:not([type])\')) {\n      if (!isVisible(el)) continue;\n      const aria = (el.getAttribute(\'aria-label\') || \'\').toLowerCase();\n      const placeholder = (el.placeholder || \'\').toLowerCase();\n      if (aria.includes(\'phone\') || placeholder.includes(\'phone\') || placeholder.includes(\'+\')) {\n        return true;\n      }\n    }\n  }\n\n  return hasTitle;\n})()\n'

async def phone_number_entry_visible(page):
    result = await evaluate_js(page, _PHONE_NUMBER_MODAL_SCRIPT)
    return bool(result)

async def wait_for_phone_verification_ui(page, timeout=240):
    '''
    Wait for Discord phone gate: Verification Required banner, Verify by Phone,
    or the Enter a phone number modal (including if the user opens it manually).
    '''

    emit('info', 'PHONE', f'Waiting for phone verification UI (banner or phone number modal, up to {int(timeout // 60)} min)')
    deadline = time.monotonic() + timeout
    last_hint = 0.0
    while time.monotonic() < deadline:
        _check_stop()
        if await phone_number_entry_visible(page):
            emit('info', 'PHONE', 'Enter a phone number modal detected — starting SMS flow')
            return 'modal'
        text = (await page_text(page)).lower()
        if 'verification required' in text:
            emit('info', 'PHONE', 'Verification Required detected')
            return 'banner'
        if 'verify by phone' in text:
            emit('info', 'PHONE', 'Verify by Phone option detected')
            return 'banner'
        elapsed = time.monotonic() - (deadline - timeout)
        if elapsed - last_hint >= 45:
            last_hint = elapsed
            emit('info', 'PHONE', 'Open phone verification manually if needed — LUNA will continue when “Enter a phone number” appears.')
        await _sleep(1)

async def _user_settings_panel_visible(page) -> bool:
    result = await evaluate_js(page, '\n        (() => {\n          const text = ((document.body && document.body.innerText) || \'\').toLowerCase();\n          if (!text.includes(\'user settings\')) return false;\n          return text.includes(\'account info\')\n            || text.includes(\'phone number\')\n            || text.includes("haven\'t added a phone");\n        })()\n        ')
    return bool(result)

async def _click_user_settings_gear(page) -> bool:
    clicked = await evaluate_js(page, '\n        (() => {\n          const isVisible = (el) => {\n            if (!el) return false;\n            const r = el.getBoundingClientRect();\n            return r.width > 4 && r.height > 4;\n          };\n          const tryClick = (el) => {\n            if (!el || !isVisible(el)) return false;\n            el.click();\n            return true;\n          };\n          for (const sel of [\'[aria-label="User Settings"]\', \'[aria-label="Settings"]\']) {\n            if (tryClick(document.querySelector(sel))) return true;\n          }\n          for (const el of document.querySelectorAll(\'button,[role="button"]\')) {\n            const aria = (el.getAttribute(\'aria-label\') || \'\').trim().toLowerCase();\n            if (aria === \'user settings\' || aria === \'settings\') {\n              if (tryClick(el)) return true;\n            }\n          }\n          return false;\n        })()\n        ')
    if clicked:
        await _sleep(1.2)
        return True
    for label in ('User Settings',):
        if not await click_by_text(page, label, timeout=5):
            continue
        await _sleep(1.2)
        return True
    return False

async def _click_account_settings_tab(page) -> bool:
    for label in ('My Account', 'Account'):
        if not await click_by_text(page, label, timeout=4):
            continue
        await _sleep(0.6)
        return True
    return True

async def _click_add_phone_in_settings(page) -> bool:
    clicked = await evaluate_js(page, '\n        (() => {\n          const isVisible = (el) => {\n            if (!el) return false;\n            const r = el.getBoundingClientRect();\n            return r.width > 4 && r.height > 4;\n          };\n          const buttons = [...document.querySelectorAll(\'button,[role="button"]\')];\n          for (const btn of buttons) {\n            if (!isVisible(btn)) continue;\n            const label = (btn.innerText || btn.textContent || \'\').trim();\n            if (label !== \'Add\') continue;\n            let node = btn.parentElement;\n            for (let depth = 0; depth < 14 && node; depth++) {\n              const chunk = (node.innerText || node.textContent || \'\').toLowerCase();\n              if (chunk.includes(\'phone number\') && chunk.includes("haven\'t added")) {\n                btn.click();\n                return true;\n              }\n              if (chunk.includes(\'phone number\') && chunk.length < 500 && !chunk.includes(\'password\')) {\n                btn.click();\n                return true;\n              }\n              node = node.parentElement;\n            }\n          }\n          return false;\n        })()\n        ')
    if clicked:
        await _sleep(0.8)
        return True
    return await click_by_text(page, 'Add', timeout=8)

async def wait_for_settings_panel(page, timeout=90) -> bool:
    emit('info', 'PHONE', f'Waiting for User Settings to load (up to {int(timeout)}s)')
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        if await _user_settings_panel_visible(page):
            emit('info', 'PHONE', 'User Settings panel is open')
            return True
        await _sleep(1)
    return False

async def open_phone_verification_via_settings(page, *, settings_timeout=90, modal_timeout=60) -> bool:
    '''Force phone modal via User Settings → Account → Add (when verification gate never appears).'''

    if await phone_number_entry_visible(page):
        return True
    from server_join import dismiss_post_verify_modals
    await dismiss_post_verify_modals(page, attempts=2)
    emit('info', 'PHONE', 'Opening User Settings to add a phone number')
    if not await _click_user_settings_gear(page):
        raise RuntimeError('Could not click User Settings (gear icon).')
    if not await wait_for_settings_panel(page, timeout=settings_timeout):
        emit('warning', 'PHONE', 'User Settings is slow to load — trying Add phone anyway')
    await _click_account_settings_tab(page)
    await _sleep(0.5)
    if not await _click_add_phone_in_settings(page):
        raise RuntimeError('Could not click "Add" next to Phone Number in User Settings.')
    emit('info', 'PHONE', 'Waiting for Enter a phone number modal after Settings → Add')
    deadline = time.monotonic() + modal_timeout
    while time.monotonic() < deadline:
        _check_stop()
        if await phone_number_entry_visible(page):
            emit('success', 'PHONE', 'Phone number modal opened from Settings')
            return True
        await _sleep(0.75)
    return False

async def wait_for_verification_required(page, timeout=120):
    '''Legacy helper — prefer wait_for_phone_verification_ui.'''

    state = await wait_for_phone_verification_ui(page, timeout=timeout)
    return state in ('banner', 'modal')

async def select_discord_phone_country(page, country_iso='US'):
    from phone_countries import (discord_country_name, discord_country_row_label, normalize_phone_country_iso)
    iso = normalize_phone_country_iso(country_iso)
    full_name = discord_country_name(iso)
    row_label = discord_country_row_label(iso)
    emit('info', 'PHONE', f'Setting Discord country to {row_label}')
    if await _discord_country_is_selected(page, iso, full_name):
        emit('success', 'PHONE', f'Discord country already set to {row_label}')
        return True
    for attempt in range(1, 4):
        _check_stop()
        if await _discord_country_is_selected(page, iso, full_name):
            emit('success', 'PHONE', f'Discord country already set to {row_label}')
            return True
        await _close_country_dropdown(page)
        await _sleep(0.2)
        combobox = await _find_country_code_combobox(page)
        if not combobox:
            raise RuntimeError('Could not find Discord Country Code dropdown on the phone modal.')
        opened = await _open_country_dropdown(page, combobox)
        if not opened:
            emit('info', 'PHONE', f'Country dropdown open failed (attempt {attempt}/3)')
            await _sleep(0.4)
            continue
        await _sleep(0.55)
        clicked = await _click_country_list_option(page, iso, full_name, row_label)
        if clicked:
            if await _wait_for_discord_country_selected(page, iso, full_name, timeout=3.0):
                emit('success', 'PHONE', f'Discord country set to {row_label}')
                return True
        if await _wait_for_discord_country_selected(page, iso, full_name, timeout=0.8):
            emit('success', 'PHONE', f'Discord country set to {row_label} (already selected)')
            return True
        emit('info', 'PHONE', f'Country select attempt {attempt}/3 — retrying dropdown')
        await _sleep(0.35)
        continue
    if await _wait_for_discord_country_selected(page, iso, full_name, timeout=1.5):
        emit('success', 'PHONE', f'Discord country set to {row_label}')
        return True
    seen = await _read_country_combobox_labels(page)
    emit('info', 'PHONE', f'Country picker text (automation read): {seen!r}')
    raise RuntimeError(f'Could not set Discord Country Code to {row_label}. Open the dropdown manually in the browser, pick the country, then click Send — or retry the run.')

async def _open_country_dropdown(page, combobox):
    """Open Discord's country picker with click only (never type into the combobox)."""

    clicked = await evaluate_js(page, '\n        (() => {\n          const isVisible = (el) => {\n            if (!el) return false;\n            const r = el.getBoundingClientRect();\n            return r.width > 8 && r.height > 8;\n          };\n          let combo = null;\n          for (const el of document.querySelectorAll(\'[role="combobox"]\')) {\n            if (!isVisible(el)) continue;\n            const aria = (el.getAttribute(\'aria-label\') || \'\').toLowerCase();\n            const text = (el.innerText || el.textContent || \'\').replace(/\\s+/g, \' \').trim();\n            if (aria.includes(\'country\') || /^[A-Z]{2}\\s/.test(text)) {\n              combo = el;\n              break;\n            }\n          }\n          if (!combo) return false;\n          const target = combo.querySelector(\'button, [role="button"]\') || combo;\n          target.scrollIntoView({ block: \'center\' });\n          target.dispatchEvent(new PointerEvent(\'pointerdown\', { bubbles: true, cancelable: true }));\n          target.dispatchEvent(new MouseEvent(\'mousedown\', { bubbles: true, cancelable: true }));\n          target.dispatchEvent(new MouseEvent(\'mouseup\', { bubbles: true, cancelable: true }));\n          target.dispatchEvent(new MouseEvent(\'click\', { bubbles: true, cancelable: true }));\n          return combo.getAttribute(\'aria-expanded\') === \'true\'\n            || !!document.querySelector(\'[role="listbox"] [role="option"]\');\n        })()\n        ')
    if clicked:
        return True
    try:
        await safe_click(combobox, 'Country Code dropdown')
    except Exception:
        return False
    await _sleep(0.35)
    expanded = await evaluate_js(page, '\n        (() => {\n          const list = document.querySelector(\'[role="listbox"] [role="option"]\');\n          return !!list;\n        })()\n        ')
    return bool(expanded)

async def _close_country_dropdown(page):
    from truedriver.core.keys import SpecialKeys
    for _ in range(2):
        try:
            await page.send_keys(SpecialKeys.ESCAPE)
        except Exception:
            pass
        await _sleep(0.15)
    await evaluate_js(page, "\n        (() => {\n          document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));\n          return true;\n        })()\n        ")
    await _sleep(0.2)

async def _click_country_list_option(page, iso, full_name, row_label):
    '''Scroll the open country list and click the matching row (handles truncated labels).'''

    name_prefix = full_name[:min(12, len(full_name))]
    picked = await evaluate_js(page, f'\n        (() => {{\n          const iso = {json.dumps(iso)};\n          const fullName = {json.dumps(full_name)};\n          const rowLabel = {json.dumps(row_label)};\n          const namePrefix = {json.dumps(name_prefix)};\n          const isVisible = (el) => {{\n            if (!el) return false;\n            const r = el.getBoundingClientRect();\n            return r.width > 0 && r.height > 0;\n          }};\n          const norm = (s) => (s || \'\').replace(/\\u2026/g, \'\').replace(/\\.\\.\\./g, \'\').replace(/\\s+/g, \' \').trim();\n          const textOf = (el) => norm(el.innerText || el.textContent || \'\');\n          const ariaOf = (el) => norm(el.getAttribute(\'aria-label\') || \'\');\n          const matches = (el) => {{\n            const text = textOf(el);\n            const aria = ariaOf(el);\n            const blob = text + \' \' + aria;\n            const dataIso = (el.getAttribute(\'data-country-code\') || (el.dataset && el.dataset.countryCode) || \'\').toUpperCase();\n            if (dataIso === iso) return true;\n            if (blob.startsWith(iso + \' \')) return true;\n            if (text === rowLabel || aria === rowLabel) return true;\n            if (aria.startsWith(iso + \' \')) return true;\n            if (text.startsWith(namePrefix) || aria.startsWith(namePrefix)) return true;\n            if (blob.includes(fullName)) return true;\n            return false;\n          }};\n          const clickEl = (el) => {{\n            el.scrollIntoView({{ block: \'center\' }});\n            try {{ el.focus(); }} catch (e) {{}}\n            el.dispatchEvent(new PointerEvent(\'pointerdown\', {{ bubbles: true, cancelable: true }}));\n            el.dispatchEvent(new MouseEvent(\'mousedown\', {{ bubbles: true, cancelable: true }}));\n            el.dispatchEvent(new MouseEvent(\'mouseup\', {{ bubbles: true, cancelable: true }}));\n            el.dispatchEvent(new MouseEvent(\'click\', {{ bubbles: true, cancelable: true }}));\n          }};\n          const scrollParent = (el) => {{\n            let node = el;\n            while (node && node !== document.body) {{\n              const style = window.getComputedStyle(node);\n              const oy = style.overflowY;\n              if ((oy === \'auto\' || oy === \'scroll\') && node.scrollHeight > node.clientHeight + 4) {{\n                return node;\n              }}\n              node = node.parentElement;\n            }}\n            return el;\n          }};\n          const listboxes = [...document.querySelectorAll(\'[role="listbox"]\')].filter(isVisible);\n          for (const list of listboxes) {{\n            const scroller = scrollParent(list);\n            scroller.scrollTop = 0;\n            for (let step = 0; step < 140; step++) {{\n              const options = list.querySelectorAll(\'[role="option"]\');\n              for (const el of options) {{\n                if (!isVisible(el)) continue;\n                if (matches(el)) {{\n                  clickEl(el);\n                  return true;\n                }}\n              }}\n              const prev = scroller.scrollTop;\n              scroller.scrollTop += Math.max(160, Math.floor(scroller.clientHeight * 0.75));\n              if (scroller.scrollTop === prev) break;\n              if (scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 2) break;\n            }}\n          }}\n          for (const el of document.querySelectorAll(\'[role="option"]\')) {{\n            if (!isVisible(el)) continue;\n            if (matches(el)) {{\n              clickEl(el);\n              return true;\n            }}\n          }}\n          return false;\n        }})()\n        ')
    if not picked:
        return False
    return True

async def _wait_for_discord_country_selected(page, iso, full_name, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        if await _discord_country_is_selected(page, iso, full_name):
            return True
        await _sleep(0.2)
    return False

def _country_label_matches(text: str, iso: str, full_name: str) -> bool:
    raw = str(text or '')
    cleaned = raw.replace('…', '').replace('...', '')
    normalized = ' '.join(cleaned.split())
    if not normalized:
        return False
    iso_u = iso.upper()
    upper = normalized.upper()
    if upper.startswith(iso_u + ' '):
        return True
    if upper.startswith(iso_u) and len(upper) <= 4:
        return True
    prefix = full_name[:min(12, len(full_name))].lower()
    lower = normalized.lower()
    if prefix and lower.startswith(prefix):
        return True
    if full_name.lower() in lower:
        return True
    return False

async def _read_country_combobox_labels(page) -> list[str]:
    labels = []
    try:
        combos = await page.query_selector_all('[role="combobox"]')
    except Exception:
        combos = []
    read_script = "(el) => { const bits = []; const walk = (node) => {   if (!node) return;   if (node.nodeType === 3 && node.textContent.trim()) bits.push(node.textContent.trim());   if (node.nodeType === 1) {     const t = (node.innerText || node.textContent || '').replace(/\\s+/g, ' ').trim();     if (t && t.length < 80) bits.push(t);   }   for (const c of node.childNodes || []) walk(c); }; walk(el); const joined = [...new Set(bits)].join(' ').replace(/\\s+/g, ' ').trim(); const aria = (el.getAttribute('aria-label') || '').trim(); return joined + '\\n' + aria;}"
    for element in combos or []:
        if await _input_is_visible(element):
            try:
                raw = await element.apply(read_script, await_promise=False)
            except Exception:
                continue
            chunk = str(raw or '')
            if '\n' in chunk:
                text, aria = chunk.split('\n', 1)
            else:
                text, aria = chunk, ''
            if text:
                labels.append(text)
            if aria:
                labels.append(aria)
    return labels

async def _country_dropdown_is_open(page) -> bool:
    combobox = await _find_country_code_combobox(page)
    if not combobox:
        return False
    try:
        open_flag = await combobox.apply("(el) => el.getAttribute('aria-expanded') === 'true'", await_promise=False)
    except Exception:
        return False
    return bool(open_flag)

async def _read_phone_modal_text(page) -> str:
    try:
        dialogs = await page.query_selector_all('[role="dialog"]')
    except Exception:
        dialogs = []
    for element in dialogs or []:
        if await _input_is_visible(element):
            try:
                raw = await element.apply("(e) => (e.innerText || e.textContent || '').replace(/\\s+/g, ' ').trim()", await_promise=False)
            except Exception:
                continue
            text = str(raw or '')
            if 'phone' not in text.lower():
                continue
            return text
    return ''

async def _discord_phone_dial_matches(page, iso: str) -> bool:
    from phone_countries import discord_dial_code
    dial = discord_dial_code(iso)
    if not dial:
        return False
    want = '+' + dial
    phone = await find_phone_number_input(page)
    if phone:
        try:
            value = str(await phone.apply("(el) => (el.value || el.placeholder || el.getAttribute('value') || '').trim()", await_promise=False) or '').strip()
        except Exception:
            value = ''
        if value == want or value.startswith(want):
            return True
        try:
            parent_text = str(await phone.apply("(el) => { const box = el.closest('div')?.parentElement; return box ? (box.innerText || '').replace(/\\s+/g, ' ').trim() : '';}", await_promise=False) or '')
        except Exception:
            parent_text = ''
        if parent_text.replace(' ', '').startswith(want.replace(' ', '')):
            return True
    try:
        inputs = await page.query_selector_all('input')
    except Exception:
        inputs = []
    for element in inputs or []:
        if not await _input_is_visible(element):
            continue
        meta = await _input_meta(element)
        if not isinstance(meta, dict):
            continue
        aria = str(meta.get('aria') or '').lower()
        name = str(meta.get('name') or '').lower()
        field_type = str(meta.get('type') or '').lower()
        if 'country' in aria:
            continue
        if 'phone' not in aria and 'phone' not in name and field_type != 'tel':
            continue
        try:
            value = str(await element.apply("(el) => el.value || ''", await_promise=False) or '').strip()
        except Exception:
            continue
        if value != want and not value.startswith(want):
            continue
        return True
    return False

async def _discord_country_is_selected(page, iso, full_name):
    for label in await _read_country_combobox_labels(page):
        if _country_label_matches(label, iso, full_name):
            return True
    combobox = await _find_country_code_combobox(page)
    if combobox:
        try:
            text = str(await combobox.apply("(el) => (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim()", await_promise=False) or '')
        except Exception:
            text = ''
        if _country_label_matches(text, iso, full_name):
            return True
    if await _discord_phone_dial_matches(page, iso):
        return True
    if not await _country_dropdown_is_open(page):
        modal = await _read_phone_modal_text(page)
        if modal and _country_label_matches(modal, iso, full_name):
            from phone_countries import discord_dial_code
            dial = discord_dial_code(iso)
            compact = modal.replace(' ', '')
            if not dial or f'+{dial}' in compact:
                return True
    return False

async def _find_country_code_combobox(page):
    try:
        combos = await page.query_selector_all('[role="combobox"]')
    except Exception:
        combos = []
    visible = []
    for element in combos or []:
        if await _input_is_visible(element):
            visible.append(element)
    if len(visible) == 1:
        return visible[0]
    for element in visible:
        try:
            label = await element.apply("(el) => (el.getAttribute('aria-label') || el.innerText || el.textContent || '').toLowerCase()", await_promise=False)
        except Exception:
            label = ''
        text = str(label or '').lower()
        if 'country' in text or text.strip().startswith(('us ', 'gb ', 'ua ', 'de ', 'fr ')):
            return element
    if visible:
        return visible[0]

async def click_by_text(page, text, timeout=45):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        try:
            element = await page.find(text, timeout=2, best_match=True)
            if element:
                await safe_click(element, text)
                return True
        except Exception:
            pass
        clicked = await evaluate_js(page, f'\n            (() => {{\n              const want = {json.dumps(text)};\n              const nodes = [...document.querySelectorAll(\'button, a, div[role="button"], span[role="button"]\')];\n              const match = nodes.find((el) => (el.innerText || \'\').trim().toLowerCase().includes(want.toLowerCase()));\n              if (!match) return false;\n              match.scrollIntoView({{ block: \'center\' }});\n              match.click();\n              return true;\n            }})()\n            ')
        if clicked:
            return True
        await _sleep(0.5)
    return False

async def focus_input(element):
    try:
        await element.scroll_into_view()
    except Exception:
        pass
    await element.apply('(el) => { el.focus(); el.click(); const len = el.value ? el.value.length : 0; el.setSelectionRange(len, len); }', await_promise=False)
    await _sleep(0.12)

async def _input_is_visible(element):
    try:
        visible = await element.apply('(el) => !!(el.offsetParent || el.getClientRects().length)')
    except Exception:
        return False
    return bool(visible)

async def _input_meta(element):
    try:
        return await element.apply("(el) => ({ maxLength: el.maxLength, type: el.type || 'text', inputMode: el.inputMode || '', auto: el.autocomplete || '', name: el.name || '', aria: el.getAttribute('aria-label') || ''})")
    except Exception:
        return {}

async def enter_sms_code(page, code):
    code = ''.join((ch for ch in str(code) if ch.isdigit()))
    if not code:
        raise RuntimeError('SMS code was empty.')
    emit('info', 'PHONE', f'Typing SMS code one digit at a time ({len(code)} digits)')
    try:
        all_inputs = await page.query_selector_all('input')
    except Exception:
        all_inputs = []
    pin_boxes = []
    single_candidates = []
    for element in all_inputs:
        if not await _input_is_visible(element):
            continue
        meta = await _input_meta(element)
        if not isinstance(meta, dict):
            continue
        auto = str(meta.get('auto') or '').lower()
        name = str(meta.get('name') or '').lower()
        aria = str(meta.get('aria') or '').lower()
        input_mode = str(meta.get('inputMode') or '').lower()
        field_type = str(meta.get('type') or 'text').lower()
        max_len = int(meta.get('maxLength') or -1)
        if field_type != 'tel' and 'phone' not in name:
            if 'phone' in aria:
                continue
        if auto == 'one-time-code' or name == 'code' or 'verification' in aria or 'digit' in aria:
            single_candidates.insert(0, element)
            continue
        if max_len == 1 and field_type in ('text', 'tel', 'number'):
            pin_boxes.append(element)
            continue
        if max_len in (2, 3) and input_mode == 'numeric':
            pin_boxes.append(element)
            continue
        if input_mode != 'numeric':
            continue
        if field_type not in ('text', 'number'):
            continue
        if not max_len <= 0:
            continue
        single_candidates.append(element)
        continue
    if len(pin_boxes) >= len(code):
        if 4 <= len(pin_boxes) <= 8:
            for index, digit in enumerate(code):
                if index >= len(pin_boxes):
                    break
                await focus_input(pin_boxes[index])
                await pin_boxes[index].send_keys(digit)
                await _sleep(0.18)
            await _sleep(0.6)
            return True
    for element in single_candidates:
        await focus_input(element)
        for digit in code:
            await element.send_keys(digit)
            await _sleep(0.18)
        await _sleep(0.6)
        return True
    for selector in ('input[autocomplete="one-time-code"]', 'input[name="code"]', 'input[inputmode="numeric"]'):
        try:
            element = await page.query_selector(selector)
        except Exception:
            element = None
        if element:
            if not await _input_is_visible(element):
                continue
        await focus_input(element)
        for digit in code:
            await element.send_keys(digit)
            await _sleep(0.18)
        await _sleep(0.6)
        return True
    return False

async def _phone_input_score(element):
    meta = await _input_meta(element)
    if not isinstance(meta, dict):
        return -999
    aria = str(meta.get('aria') or '').lower()
    name = str(meta.get('name') or '').lower()
    field_type = str(meta.get('type') or 'text').lower()
    score = 0
    if 'phone number' in aria:
        score += 10
    if name == 'phone' or 'phone' in name:
        score += 8
    if field_type == 'tel':
        score += 4
    if 'country' in aria:
        score -= 8
    return score

async def find_phone_number_input(page):
    try:
        all_inputs = await page.query_selector_all('input')
    except Exception:
        all_inputs = []
    best = None
    best_score = -999
    for element in all_inputs:
        if await _input_is_visible(element):
            score = await _phone_input_score(element)
            if score > best_score:
                best_score = score
                best = element
    if best and best_score > 0:
        return best
    visible = [el for el in all_inputs if await _input_is_visible(el)]
    if len(visible) >= 2:
        return visible[-1]
    if visible:
        return visible[0]

def normalize_national_digits(national, country='US'):
    digits = ''.join((ch for ch in str(national) if ch.isdigit()))
    iso = (country or 'US').strip().upper()
    strip_codes = {'US': '1', 'CA': '1', 'GB': '44', 'DE': '49', 'FR': '33', 'NL': '31', 'UA': '380', 'PL': '48', 'RO': '40', 'PH': '63', 'IN': '91', 'BR': '55', 'MX': '52', 'AU': '61'}
    cc = strip_codes.get(iso)
    if cc and digits.startswith(cc) and len(digits) > len(cc) + 6:
        digits = digits[len(cc):]
    if iso == 'US' and len(digits) == 11 and digits.startswith('1'):
        return digits[1:]
    return digits

async def type_phone_number_human(page, national, country='US'):
    '''Click the Phone Number field and type digits slowly (avoids paste detection).'''

    digits = normalize_national_digits(national, country)
    if not digits:
        return False
    element = await find_phone_number_input(page)
    if not element:
        return False
    from truedriver.core.keys import SpecialKeys
    emit('info', 'PHONE', f'Typing phone number digit-by-digit ({len(digits)} digits)')
    await focus_input(element)
    await _sleep(0.2)
    try:
        await element.clear_input()
    except Exception:
        pass
    await _sleep(0.15)
    try:
        await element.send_keys(SpecialKeys.CONTROL, 'a')
        await _sleep(0.1)
        await element.send_keys(SpecialKeys.BACKSPACE)
        await _sleep(0.15)
    except Exception:
        pass
    for digit in digits:
        await element.send_keys(digit)
        await _sleep(random.uniform(0.14, 0.26))
    await _sleep(0.45)
    return True

_INVALID_PHONE_SCRIPT = '\n(() => {\n  const isVisible = (el) => {\n    if (!el) return false;\n    const r = el.getBoundingClientRect();\n    return r.width > 2 && r.height > 2;\n  };\n  for (const el of document.querySelectorAll(\'[role="alert"], span, div, p, label\')) {\n    if (!isVisible(el)) continue;\n    const t = (el.innerText || el.textContent || \'\').trim().toLowerCase();\n    if (t === \'invalid phone number\' || t.startsWith(\'invalid phone number\')) return true;\n  }\n  const body = ((document.body && document.body.innerText) || \'\').toLowerCase();\n  return body.includes(\'enter a phone number\') && body.includes(\'invalid phone number\');\n})()\n'
_SMS_CODE_STEP_SCRIPT = "\n(() => {\n  const body = ((document.body && document.body.innerText) || '').toLowerCase();\n  if (body.includes('invalid phone number')) return false;\n  if (body.includes('verification code') || body.includes('enter the code')) return true;\n  let otp = 0;\n  for (const el of document.querySelectorAll('input')) {\n    if (!(el.offsetParent || el.getClientRects().length)) continue;\n    const aria = (el.getAttribute('aria-label') || '').toLowerCase();\n    const name = (el.name || '').toLowerCase();\n    if (el.autocomplete === 'one-time-code' || name === 'code' || aria.includes('digit')) otp += 1;\n    else if (el.maxLength === 1 && (el.type === 'text' || el.type === 'tel' || el.type === 'number')) otp += 1;\n  }\n  return otp >= 4;\n})()\n"

async def discord_invalid_phone_number_visible(page) -> bool:
    result = await evaluate_js(page, _INVALID_PHONE_SCRIPT)
    return bool(result)

async def discord_sms_code_step_visible(page) -> bool:
    result = await evaluate_js(page, _SMS_CODE_STEP_SCRIPT)
    return bool(result)

async def wait_after_phone_send(page, timeout=14) -> str:
    """Returns 'invalid', 'code', or 'unknown'."""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_stop()
        if await discord_invalid_phone_number_visible(page):
            return 'invalid'
        if await discord_sms_code_step_visible(page):
            return 'code'
        await _sleep(0.45)
    if await discord_invalid_phone_number_visible(page):
        return 'invalid'
    if await discord_sms_code_step_visible(page):
        return 'code'
    return 'unknown'

async def release_rejected_phone_order(order, *, reason: str) -> None:
    log_source = provider_log_source()
    provider = active_phone_provider()
    emit('warning', log_source, reason)
    if provider == 'SMSNitro':
        emit('info', log_source, 'Waiting for SMS Nitro cancel window (~2 min on server 1) before refund')
    await asyncio.to_thread(cancel_order, order['order_id'], order)

async def clear_phone_number_input(page) -> None:
    element = await find_phone_number_input(page)
    if not element:
        return
    from truedriver.core.keys import SpecialKeys
    await focus_input(element)
    try:
        await element.clear_input()
    except Exception:
        pass
    try:
        await element.send_keys(SpecialKeys.CONTROL, 'a')
        await _sleep(0.08)
        await element.send_keys(SpecialKeys.BACKSPACE)
    except Exception:
        pass
    await _sleep(0.2)

async def fill_discord_phone_modal(page, national, country='US'):
    return await type_phone_number_human(page, national, country=country)

async def fill_first_matching_input(page, selectors, value, label):
    for selector in selectors:
        try:
            element = await page.query_selector(selector)
        except Exception:
            element = None
        if element:
            if not await _input_is_visible(element):
                continue
        await focus_input(element)
        try:
            await element.clear_input()
        except Exception:
            pass
        await element.send_keys(str(value))
        return True
    return False

async def run_phone_verification(page, account, country='US'):
    from discord_register import (_fill_input, _safe_page_get, evaluate_js_bounded)
    from browser_stealth import reduce_chrome_ui_noise
    from phone_countries import normalize_phone_country_iso
    country = normalize_phone_country_iso(country)
    if await phone_number_entry_visible(page):
        emit('info', 'PHONE', 'Phone number modal already open')
        ui_state = 'modal'
    else:
        current = str(await evaluate_js_bounded(page, 'location.href', timeout=8) or '')
        if 'discord.com/channels' in current:
            emit('info', 'PHONE', 'Using current Discord channels page (no reload)')
        else:
            emit('info', 'PHONE', 'Opening discord.com/channels/@me')
            await _safe_page_get(page, 'https://discord.com/channels/@me', timeout=45)
        await reduce_chrome_ui_noise(page)
        await _sleep(2)
        ui_state = await wait_for_phone_verification_ui(page, timeout=240)
    if not ui_state:
        emit('info', 'PHONE', 'Verification Required never appeared — forcing phone flow via Settings → Add phone')
        if await open_phone_verification_via_settings(page):
            ui_state = 'modal'
        else:
            raise RuntimeError('Phone verification is enabled but Discord did not show the phone gate within 4 minutes and Settings → "Add" phone could not open the number modal.')
    if ui_state == 'banner':
        emit('info', 'PHONE', 'Clicking Verify by Phone')
        if not await click_by_text(page, 'Verify by Phone', timeout=30):
            if not await click_by_text(page, 'Verify By Phone', timeout=10):
                if not await phone_number_entry_visible(page):
                    raise RuntimeError('Could not find Verify by Phone or the phone number modal.')
        await _sleep(1.5)
        modal_deadline = time.monotonic() + 90
        while time.monotonic() < modal_deadline:
            _check_stop()
            if await phone_number_entry_visible(page):
                pass
            else:
                await _sleep(0.75)
                if not time.monotonic() < modal_deadline:
                    break
                continue
        raise RuntimeError('Clicked Verify by Phone but "Enter a phone number" modal did not appear.')
    if not await phone_number_entry_visible(page):
        raise RuntimeError('Phone verification started but "Enter a phone number" modal is not visible.')
    country = normalize_phone_country_iso(country)
    await select_discord_phone_country(page, country)
    log_source = provider_log_source()
    provider_name = active_phone_provider()
    ProviderError = provider_error_type()
    order = None
    last_failure = 'Discord rejected every SMS number.'
    for attempt in range(1, PHONE_NUMBER_MAX_ATTEMPTS + 1):
        _check_stop()
        emit('info', log_source, f'Ordering Discord number from {provider_name} (attempt {attempt}/{PHONE_NUMBER_MAX_ATTEMPTS})')
        try:
            order = await asyncio.to_thread(purchase_discord_number, country)
        except ProviderError as error:
            raise RuntimeError(str(error)) from error
        emit('info', log_source, f'Using number ending in {order['national'][-4:]}')
        phone_entered = await type_phone_number_human(page, order['national'], country=country)
        if not phone_entered:
            await release_rejected_phone_order(order, reason='Could not type into Discord phone field')
            order = None
            last_failure = 'Could not find Discord phone number input.'
            continue
        await _sleep(0.65)
        if await discord_invalid_phone_number_visible(page):
            await release_rejected_phone_order(order, reason='Discord marked this number as invalid before Send')
            await clear_phone_number_input(page)
            order = None
            last_failure = 'Discord reported invalid phone number.'
            continue
        if not await click_by_text(page, 'Send', timeout=8):
            await click_by_text(page, 'Next', timeout=8)
        await click_by_text(page, 'Continue', timeout=5)
        send_result = await wait_after_phone_send(page)
        if send_result != 'invalid':
            if await discord_invalid_phone_number_visible(page):
                await release_rejected_phone_order(order, reason='Discord reported invalid phone number after Send')
                await clear_phone_number_input(page)
                order = None
                last_failure = 'Discord reported invalid phone number.'
                continue
        break
    else:
        raise RuntimeError(f'Phone verification failed after {PHONE_NUMBER_MAX_ATTEMPTS} numbers: {last_failure}')
    emit('info', log_source, 'Waiting for SMS verification code')
    try:
        code = await asyncio.to_thread(wait_for_sms_code, order['order_id'], SMS_WAIT_TIMEOUT_SECONDS, 4)
    except ProviderError as error:
        await asyncio.to_thread(cancel_order, order['order_id'], order)
        raise RuntimeError(str(error)) from error
    emit('info', log_source, 'SMS code received')
    if not await enter_sms_code(page, code):
        await asyncio.to_thread(cancel_order, order['order_id'], order)
        raise RuntimeError('Could not find SMS code input on Discord.')
    await _sleep(2.5)
    emit('info', 'PHONE', 'Confirming account password')
    password = account.get('password') or ''
    if password:
        filled = await fill_first_matching_input(page, ['input[type="password"]', 'input[name="password"]'], password, 'password confirmation')
        if not filled:
            await _fill_input(page, 'input[type="password"]', password, 'password confirmation')
        await _sleep(0.3)
        await click_by_text(page, 'Confirm', timeout=10)
        await click_by_text(page, 'Submit', timeout=10)
        await click_by_text(page, 'Continue', timeout=8)
    await _sleep(3)
    await asyncio.to_thread(complete_order, order['order_id'])
    emit('success', 'PHONE', 'Phone verification completed')
    return True

