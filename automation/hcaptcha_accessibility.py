'''
hCaptcha accessibility challenge automation (menu → text questions → OpenRouter).

Site owners choose which hCaptcha menu items appear. Discord registration includes
"Accessibility Challenge"; the public accounts.hcaptcha.com demo typically does not
(only Cookie / Report / Information). OpenRouter mode requires that menu row.
'''

from __future__ import annotations
import asyncio
import json
import time
from captcha_provider import captcha_log_source
from openrouter_client import OpenRouterError, answer_accessibility_question
from session_control import should_stop

def emit(level, source, message):
    print(json.dumps({'type': 'log', 'level': level, 'source': source, 'message': message}), flush=True)

def _check_stop():
    if should_stop():
        from discord_register import SessionStopped
        raise SessionStopped('Stopped by user')

async def _sleep(seconds):
    from discord_register import _sleep as discord_sleep
    await discord_sleep(seconds)

async def evaluate_js(page, script, *args):
    from discord_register import evaluate_js as run_js
    if args:
        arg_json = json.dumps(args[0])
        wrapped = f'({script})({arg_json})'
        return await run_js(page, wrapped)
    return await run_js(page, script)

async def _eval_on_frame(page, frame, expression, *, await_promise=False):
    '''Run JS inside a cross-origin iframe (truedriver switch_to_frame eval is broken on some builds).'''

    from truedriver import cdp
    context_id = await page.send(cdp.page.create_isolated_world(frame.id_, world_name='luna_hcaptcha', grant_univeral_access=True))
    remote_object, errors = await page.send(cdp.runtime.evaluate(expression=expression, context_id=context_id, return_by_value=True, user_gesture=True, await_promise=await_promise, allow_unsafe_eval_blocked_by_csp=True))
    if errors:
        return
    if remote_object:
        return remote_object.value

_TEXT_CHALLENGE_LOCAL_POINT = '\n(() => {\n  const LABEL = \'Accessibility Challenge\';\n  const norm = (value) => String(value || \'\').replace(/\\s+/g, \' \').trim();\n  let best = null;\n  let bestArea = Infinity;\n\n  const consider = (el, via) => {\n    if (!el || !el.getBoundingClientRect) return;\n    const r = el.getBoundingClientRect();\n    if (r.width < 8 || r.height < 8) return;\n    const area = r.width * r.height;\n    if (area >= bestArea || area > 120000) return;\n    bestArea = area;\n    best = {\n      x: r.left + r.width / 2,\n      y: r.top + r.height / 2,\n      w: r.width,\n      h: r.height,\n      via,\n    };\n  };\n\n  const visit = (root) => {\n    if (!root || !root.querySelectorAll) return;\n    const byId = root.querySelector(\'#text_challenge\');\n    if (byId) consider(byId, \'text_challenge\');\n    for (const el of root.querySelectorAll(\'#text_challenge, [role="menuitem"], button, a, li, div, span, p\')) {\n      if (el.id === \'text_challenge\') consider(el, \'text_challenge\');\n      if (norm(el.innerText || el.textContent) === LABEL) consider(el, \'label\');\n    }\n    let menu = null;\n    let menuArea = Infinity;\n    for (const el of root.querySelectorAll(\'div, ul, nav, section\')) {\n      const text = el.innerText || \'\';\n      if (!text.includes(\'Accessibility Challenge\') || !text.includes(\'Report Bug\')) continue;\n      const r = el.getBoundingClientRect();\n      const area = r.width * r.height;\n      if (r.width < 80 || r.height < 70 || r.width > 360 || area >= menuArea) continue;\n      menu = r;\n      menuArea = area;\n    }\n    if (menu && !best) {\n      best = {\n        x: menu.left + menu.width / 2,\n        y: menu.top + menu.height * 0.375,\n        w: menu.width,\n        h: menu.height,\n        via: \'menu-row\',\n      };\n    }\n    for (const host of root.querySelectorAll(\'*\')) {\n      if (host.shadowRoot) visit(host.shadowRoot);\n    }\n  };\n\n  visit(document);\n  return best;\n})()\n'

async def _frame_by_id(page, frame_id):
    if not frame_id:
        return
    for frame in await page.get_frames():
        if frame.id_ != frame_id:
            continue
        return frame

async def _iframe_offset_in_parent(page, parent, child_url):
    '''Viewport offset of the child iframe element inside parent (cross-origin safe).'''

    expr = "((childUrl) => { const want = String(childUrl || '').split('#')[0]; const visit = (root) => {   if (!root || !root.querySelectorAll) return null;   for (const fr of root.querySelectorAll('iframe')) {     const src = String(fr.src || '').split('#')[0];     if (!src || !want) continue;     if (src === want || want.indexOf(src) === 0 || src.indexOf(want) === 0) {       const r = fr.getBoundingClientRect();       if (r.width > 2 && r.height > 2) return { x: r.left, y: r.top, w: r.width, h: r.height };     }   }   for (const host of root.querySelectorAll('*')) {     if (host.shadowRoot) {       const nested = visit(host.shadowRoot);       if (nested) return nested;     }   }   return null; }; return visit(document);})(" + json.dumps(child_url or '') + ')'
    rect = await _eval_on_frame(page, parent, expr)
    if isinstance(rect, dict) and rect.get('x') is not None:
        return float(rect['x']), float(rect['y'])

async def _frame_viewport_origin(page, frame):
    '''Top-left of this frame in the main viewport. frameElement is null cross-origin, so walk parents.'''

    origin_x = 0.0
    origin_y = 0.0
    current = frame
    for _ in range(8):
        parent_id = getattr(current, 'parent_id', None)
        if not parent_id:
            return origin_x, origin_y
        parent = await _frame_by_id(page, parent_id)
        if parent is None:
            return origin_x, origin_y
        offset = await _iframe_offset_in_parent(page, parent, current.url or '')
        if offset is None:
            return origin_x, origin_y
        origin_x += offset[0]
        origin_y += offset[1]
        current = parent
    return origin_x, origin_y

async def _hcaptcha_frames(page):
    await page.switch_to_main_frame()
    frames = list(await page.get_frames())
    result = []
    ids = set()
    for frame in frames:
        url = (frame.url or '').lower()
        if 'discord.com' in url and 'hcaptcha' not in url:
            continue
        if 'hcaptcha' in url:
            result.append(frame)
            ids.add(frame.id_)
    for frame in frames:
        parent_id = getattr(frame, 'parent_id', None)
        if parent_id not in ids:
            continue
        if frame.id_ not in ids:
            result.append(frame)
            ids.add(frame.id_)
    return result

async def _any_hcaptcha_frame(page, js_expression):
    for frame in sorted(await _hcaptcha_frames(page), key=_frame_sort_key, reverse=True):
        try:
            value = await _eval_on_frame(page, frame, js_expression)
        except Exception:
            continue
        if value:
            return value, frame
    return (None, None)

def _frame_sort_key(frame):
    url = (frame.url or '').lower()
    score = 0
    if 'newassets' in url or '/captcha/' in url:
        score += 10
    if 'anchor' in url:
        score -= 5
    return score, url

async def _eval_in_hcaptcha_frames(page, expression, *, want_truthy=True):
    frames = sorted(await _hcaptcha_frames(page), key=_frame_sort_key, reverse=True)
    for frame in frames:
        try:
            value = await _eval_on_frame(page, frame, expression)
        except Exception:
            continue
        if want_truthy:
            if value:
                return value, frame
                if value is not None:
                    return value, frame
    return (None, None)

async def _run_in_every_hcaptcha_frame(page, js_expression):
    '''Run a JS IIFE/expression in each hCaptcha iframe until one returns truthy.'''

    value, _frame = await _eval_in_hcaptcha_frames(page, js_expression, want_truthy=True)
    return value

def _is_visual_hcaptcha_prompt(prompt):
    lower = str(prompt or '').lower()
    if not lower:
        return False
    visual_markers = ('click', 'drag', 'select all', 'select every', 'images', 'picture', 'tap ', 'move ', 'fits', 'vehicle', 'motorcycle', 'traffic light', 'boat', 'bus', 'bicycle', 'crosswalk', 'challeng', 'use the arrows', 'rotate')
    return any((marker in lower for marker in visual_markers))

def _is_accessibility_text_round(prompt, options):
    if options and len(options) >= 2:
        return not _is_visual_hcaptcha_prompt(prompt)
    if not prompt:
        return False
    if _is_visual_hcaptcha_prompt(prompt):
        return False
    return len(prompt) > 12

async def captcha_still_visible(page):
    from discord_register import captcha_challenge_visible
    await page.switch_to_main_frame()
    return await captcha_challenge_visible(page)

_EXTRACT_CHALLENGE_STATE = '\n(() => {\n  const bodyText = (document.body && document.body.innerText) ? document.body.innerText : \'\';\n  const promptEl =\n    document.querySelector(\'.prompt-text\') ||\n    document.querySelector(\'#prompt-text\') ||\n    document.querySelector(\'.challenge-text\') ||\n    document.querySelector(\'h2\');\n\n  let prompt = (promptEl && (promptEl.innerText || promptEl.textContent))\n    ? (promptEl.innerText || promptEl.textContent).trim()\n    : \'\';\n\n  const options = [];\n  const seen = new Set();\n  for (const el of document.querySelectorAll(\'.answer-text, .task-answer, button, label, [role="radio"]\')) {\n    const text = (el.innerText || el.textContent || \'\').replace(/\\s+/g, \' \').trim();\n    if (!text || text.length > 180) continue;\n    const key = text.toLowerCase();\n    if (seen.has(key)) continue;\n    if (/^(next|verify|submit|skip|menu|close|refresh)$/i.test(text)) continue;\n    seen.add(key);\n    options.push(text);\n  }\n\n  return { prompt, options: options.slice(0, 12) };\n})()\n'
_CLICK_MENU_SCRIPT = '\n(() => {\n  const visit = (root) => {\n    if (!root) return null;\n    const selectors = [\'#menu-info\', \'#info\', \'button.info\'];\n    for (const sel of selectors) {\n      try {\n        const el = root.querySelector(sel);\n        if (el) return el;\n      } catch (e) {}\n    }\n    for (const el of root.querySelectorAll(\'button, div[role="button"], a\')) {\n      const label = ((el.getAttribute(\'aria-label\') || \'\') + \' \' + (el.title || \'\')).toLowerCase();\n      if (\n        label.includes(\'information about hcaptcha\') ||\n        label.includes(\'accessibility options\') ||\n        label.includes(\'more options\')\n      ) {\n        return el;\n      }\n    }\n    for (const node of root.querySelectorAll(\'*\')) {\n      if (node.shadowRoot) {\n        const found = visit(node.shadowRoot);\n        if (found) return found;\n      }\n    }\n    return null;\n  };\n\n  const target = visit(document);\n  if (!target) return false;\n  target.scrollIntoView({ block: \'center\', inline: \'center\' });\n  target.click();\n  return true;\n})()\n'
_HAS_MENU_BUTTON_SCRIPT = "\n(() => {\n  const visit = (root) => {\n    if (!root) return false;\n    if (root.querySelector && root.querySelector('#menu-info, #info, button.info')) return true;\n    for (const node of root.querySelectorAll('*')) {\n      if (node.shadowRoot && visit(node.shadowRoot)) return true;\n    }\n    return false;\n  };\n  return visit(document);\n})()\n"
_CLICK_ACCESSIBILITY_SCRIPT = '\n(() => {\n  const LABEL = \'Accessibility Challenge\';\n  const norm = (value) => String(value || \'\').replace(/\\s+/g, \' \').trim();\n\n  const toPagePoint = (el) => {\n    const r = el.getBoundingClientRect();\n    let x = r.left + r.width / 2;\n    let y = r.top + r.height / 2;\n    let w = window;\n    while (w !== w.top) {\n      const frameEl = w.frameElement;\n      if (!frameEl) break;\n      const fr = frameEl.getBoundingClientRect();\n      x += fr.left;\n      y += fr.top;\n      w = w.parent;\n    }\n    return { x, y, via: el.id === \'text_challenge\' ? \'text_challenge\' : \'label\' };\n  };\n\n  const firePointerClick = (el) => {\n    const opts = { bubbles: true, cancelable: true, view: window, button: 0 };\n    try {\n      el.dispatchEvent(new PointerEvent(\'pointerdown\', opts));\n      el.dispatchEvent(new PointerEvent(\'pointerup\', opts));\n    } catch (e) {}\n    el.dispatchEvent(new MouseEvent(\'mousedown\', opts));\n    el.dispatchEvent(new MouseEvent(\'mouseup\', opts));\n    el.dispatchEvent(new MouseEvent(\'click\', opts));\n    if (typeof el.click === \'function\') el.click();\n  };\n\n  const findByTextChallengeId = (root) => {\n    if (!root) return null;\n    try {\n      const el = root.querySelector(\'#text_challenge\');\n      if (el) {\n        const box = el.getBoundingClientRect();\n        if (box.width >= 2 && box.height >= 2) return el;\n      }\n    } catch (e) {}\n    for (const host of root.querySelectorAll(\'*\')) {\n      if (host.shadowRoot) {\n        const nested = findByTextChallengeId(host.shadowRoot);\n        if (nested) return nested;\n      }\n    }\n    return null;\n  };\n\n  const findRowByLabel = (root) => {\n    if (!root) return null;\n    const candidates = [];\n    for (const el of root.querySelectorAll(\'[role="menuitem"], button, a, li, div, span, p\')) {\n      const text = norm(el.innerText || el.textContent);\n      if (text !== LABEL) continue;\n      const box = el.getBoundingClientRect();\n      if (box.width < 2 || box.height < 2) continue;\n      candidates.push({ el, area: box.width * box.height });\n    }\n    if (candidates.length) {\n      candidates.sort((a, b) => a.area - b.area);\n      const pick = candidates[0].el;\n      return pick.closest(\'[role="menuitem"], button, a, li, div[role="button"]\') || pick;\n    }\n    if (root.body) {\n      const walker = document.createTreeWalker(root.body, NodeFilter.SHOW_TEXT);\n      let node;\n      while ((node = walker.nextNode())) {\n        if (norm(node.textContent) !== LABEL) continue;\n        let el = node.parentElement;\n        for (let i = 0; i < 10 && el; i++) {\n          const box = el.getBoundingClientRect();\n          if (box.width >= 40 && box.height >= 14) return el;\n          el = el.parentElement;\n        }\n      }\n    }\n    for (const host of root.querySelectorAll(\'*\')) {\n      if (host.shadowRoot) {\n        const nested = findRowByLabel(host.shadowRoot);\n        if (nested) return nested;\n      }\n    }\n    return null;\n  };\n\n  const row = findByTextChallengeId(document) || findRowByLabel(document);\n  if (!row) return null;\n  row.scrollIntoView({ block: \'center\', inline: \'nearest\' });\n  firePointerClick(row);\n  const pt = toPagePoint(row);\n  return { pageX: pt.x, pageY: pt.y, via: pt.via };\n})()\n'
_ACCESSIBILITY_ITEM_PAGE_POINT_SCRIPT = '\n(() => {\n  const LABEL = \'Accessibility Challenge\';\n  const norm = (value) => String(value || \'\').replace(/\\s+/g, \' \').trim();\n\n  const findByTextChallengeId = (root) => {\n    if (!root) return null;\n    try {\n      const el = root.querySelector(\'#text_challenge\');\n      if (el) {\n        const r = el.getBoundingClientRect();\n        if (r.width >= 2 && r.height >= 2) return el;\n      }\n    } catch (e) {}\n    for (const host of root.querySelectorAll(\'*\')) {\n      if (host.shadowRoot) {\n        const nested = findByTextChallengeId(host.shadowRoot);\n        if (nested) return nested;\n      }\n    }\n    return null;\n  };\n\n  const findRowByLabel = (root) => {\n    if (!root) return null;\n    for (const el of root.querySelectorAll(\'[role="menuitem"], button, a, li, div, span, p\')) {\n      if (norm(el.innerText || el.textContent) !== LABEL) continue;\n      const r = el.getBoundingClientRect();\n      if (r.width >= 2 && r.height >= 2) {\n        return el.closest(\'[role="menuitem"], button, a, li, div[role="button"]\') || el;\n      }\n    }\n    for (const host of root.querySelectorAll(\'*\')) {\n      if (host.shadowRoot) {\n        const nested = findRowByLabel(host.shadowRoot);\n        if (nested) return nested;\n      }\n    }\n    return null;\n  };\n\n  const row = findByTextChallengeId(document) || findRowByLabel(document);\n  if (!row) return null;\n  const r = row.getBoundingClientRect();\n  let x = r.left + r.width / 2;\n  let y = r.top + r.height / 2;\n  let w = window;\n  while (w !== w.top) {\n    const frameEl = w.frameElement;\n    if (!frameEl) break;\n    const fr = frameEl.getBoundingClientRect();\n    x += fr.left;\n    y += fr.top;\n    w = w.parent;\n  }\n  return { pageX: x, pageY: y };\n})()\n'
_MENU_OPEN_SCRIPT = '\n(() => {\n  const norm = (value) => String(value || \'\').replace(/\\s+/g, \' \').trim();\n  const visibleLabel = (root, label) => {\n    if (!root) return false;\n    for (const el of root.querySelectorAll(\'[role="menuitem"], button, a, li, div, span, p\')) {\n      const text = norm(el.innerText || el.textContent);\n      if (text !== label) continue;\n      const r = el.getBoundingClientRect();\n      if (r.width >= 2 && r.height >= 2) return true;\n    }\n    for (const host of root.querySelectorAll(\'*\')) {\n      if (host.shadowRoot && visibleLabel(host.shadowRoot, label)) return true;\n    }\n    return false;\n  };\n  return (\n    visibleLabel(document, \'Report Bug\') &&\n    (visibleLabel(document, \'Information\') || visibleLabel(document, \'Accessibility Cookie\'))\n  );\n})()\n'
_ACCESSIBILITY_CHALLENGE_OFFERED_SCRIPT = '\n(() => {\n  const visitId = (root) => {\n    if (!root) return false;\n    try {\n      const el = root.querySelector(\'#text_challenge\');\n      if (el) {\n        const r = el.getBoundingClientRect();\n        if (r.width >= 2 && r.height >= 2) return true;\n      }\n    } catch (e) {}\n    for (const host of root.querySelectorAll(\'*\')) {\n      if (host.shadowRoot && visitId(host.shadowRoot)) return true;\n    }\n    return false;\n  };\n  if (visitId(document)) return true;\n\n  const norm = (value) => String(value || \'\').replace(/\\s+/g, \' \').trim();\n  const visibleLabel = (root, label) => {\n    if (!root) return false;\n    for (const el of root.querySelectorAll(\'[role="menuitem"], button, a, li, div, span, p\')) {\n      const text = norm(el.innerText || el.textContent);\n      if (text !== label) continue;\n      const r = el.getBoundingClientRect();\n      if (r.width >= 2 && r.height >= 2) return true;\n    }\n    for (const host of root.querySelectorAll(\'*\')) {\n      if (host.shadowRoot && visibleLabel(host.shadowRoot, label)) return true;\n    }\n    return false;\n  };\n  return visibleLabel(document, \'Accessibility Challenge\');\n})()\n'
_MENU_DROPDOWN_VISIBLE_SCRIPT = _MENU_OPEN_SCRIPT
_CLICK_ANSWER_SCRIPT = '\n((answer) => {\n  const want = String(answer || \'\').trim().toLowerCase();\n  const norm = (s) => String(s || \'\').replace(/\\s+/g, \' \').trim().toLowerCase();\n  for (const el of document.querySelectorAll(\'button, label, [role="radio"], .answer-text, .task-answer\')) {\n    const text = norm(el.innerText || el.textContent);\n    if (!text) continue;\n    if (text === want || text.includes(want) || want.includes(text)) {\n      el.click();\n      return true;\n    }\n  }\n  return false;\n})\n'
_TYPE_ANSWER_SCRIPT = '\n((answer) => {\n  const input = document.querySelector(\'input[type="text"], input:not([type="hidden"])\');\n  if (!input) return false;\n  input.focus();\n  input.value = String(answer || \'\');\n  input.dispatchEvent(new Event(\'input\', { bubbles: true }));\n  input.dispatchEvent(new Event(\'change\', { bubbles: true }));\n  return true;\n})\n'
_CLICK_NEXT_SCRIPT = '\n(() => {\n  for (const el of document.querySelectorAll(\'button, div[role="button"]\')) {\n    const text = (el.innerText || el.textContent || \'\').trim().toLowerCase();\n    if (text === \'next\' || text === \'verify\' || text === \'submit\' || text === \'continue\') {\n      el.click();\n      return true;\n    }\n  }\n  return false;\n})()\n'

async def _in_challenge_frame(page, js_expression):
    value, _frame = await _eval_in_hcaptcha_frames(page, js_expression, want_truthy=True)
    return value

_luna_last_menu_click: 'dict[int, float]' = {}

async def _hcaptcha_oopif_mode(page) -> 'bool':
    '''Discord embeds hCaptcha in OOPIF: not in Page.getFrameTree, no isolated-world eval.'''

    for frame in await _hcaptcha_frames(page):
        url = (frame.url or '').lower()
        if 'hcaptcha' not in url:
            continue
        try:
            ok = await _eval_on_frame(page, frame, '(() => true)()')
        except Exception:
            ok = None
        if ok:
            return False
    rect = await _challenge_iframe_rect(page)
    return isinstance(rect, dict) and float(rect.get('w') or 0) > 180

def _accessibility_row_click_points(rect):
    '''Viewport click points for menu row #text_challenge (2nd row, 48px tiles).'''

    x0 = float(rect['x'])
    y0 = float(rect['y'])
    w = float(rect['w'])
    h = float(rect['h'])
    row_h = 48.0
    menu_w = 250.0
    btn_x = x0 + max(28.0, w * 0.07)
    btn_y = y0 + h - max(24.0, h * 0.075)
    menu_left = x0 + max(12.0, w * 0.035)
    cx = menu_left + menu_w / 2.0
    points = []
    for row_count in (4, 3):
        menu_bottom = btn_y - 6.0
        menu_top = menu_bottom - row_h * row_count
        for row_index in (1, 0, 2):
            cy = menu_top + row_h * (row_index + 0.5)
            points.append((cx, cy))
    for dy in (-118, -102, -86, -134, -150, -70):
        points.append((btn_x + 95.0, btn_y + dy))
    return points

async def _click_accessibility_row_coordinates(page):
    from discord_register import click_page_point
    rect = await _challenge_iframe_rect(page)
    if not (isinstance(rect, dict) and rect.get('w')):
        return False
    for px, py in _accessibility_row_click_points(rect):
        emit('info', captcha_log_source(), f'Clicking Accessibility Challenge (coords) at ({px:.0f}, {py:.0f})')
        await click_page_point(page, px, py)
        await _sleep(0.95)
        if await _accessibility_activated(page):
            return True
    return False

async def _click_hcaptcha_menu_button(page, *, force=False):
    '''Single trusted click on Γï«; debounced so we do not toggle the menu closed again.'''

    from discord_register import click_page_point
    oopif = await _hcaptcha_oopif_mode(page)
    if not oopif:
        if await _hcaptcha_widget_menu_open(page):
            return True
    page_key = id(page)
    now = time.monotonic()
    if not force:
        if now - _luna_last_menu_click.get(page_key, 0.0) < 2.8:
            return True
    rect = await _challenge_iframe_rect(page)
    if not (isinstance(rect, dict) and rect.get('w')):
        return False
    x0 = float(rect['x'])
    y0 = float(rect['y'])
    w = float(rect['w'])
    h = float(rect['h'])
    menu_x = x0 + max(22.0, w * 0.06)
    menu_y = y0 + h - max(22.0, h * 0.08)
    emit('info', captcha_log_source(), 'Clicking hCaptcha Γï« menu (coordinate)')
    await click_page_point(page, menu_x, menu_y)
    _luna_last_menu_click[page_key] = time.monotonic()
    await _sleep(0.65)
    return True

async def _challenge_iframe_rect(page):
    from discord_register import evaluate_js as main_eval
    await page.switch_to_main_frame()
    return await main_eval(page, "\n        (() => {\n          let best = null;\n          const visit = (root) => {\n            if (!root || !root.querySelectorAll) return;\n            for (const fr of root.querySelectorAll('iframe')) {\n              const src = (fr.src || '').toLowerCase();\n              if (!src.includes('hcaptcha')) continue;\n              const r = fr.getBoundingClientRect();\n              if (r.width < 180 || r.height < 180) continue;\n              const area = r.width * r.height;\n              if (!best || area > best.area) {\n                best = { x: r.x, y: r.y, w: r.width, h: r.height, area, src };\n              }\n            }\n            for (const host of root.querySelectorAll('*')) {\n              if (host.shadowRoot) visit(host.shadowRoot);\n            }\n          };\n          visit(document);\n          return best;\n        })()\n        ")

async def _click_challenge_footer_points(page):
    return await _click_hcaptcha_menu_button(page)

async def _challenge_ui_ready(page):
    if await _hcaptcha_oopif_mode(page):
        rect = await _challenge_iframe_rect(page)
        return isinstance(rect, dict) and float(rect.get('w') or 0) > 180
    script = "\n    (() => {\n      const hasMenu = !!document.querySelector('#menu-info, #info, button.info, #prompt-text, .prompt-text');\n      const body = (document.body && document.body.innerText) || '';\n      return hasMenu || body.length > 80;\n    })()\n    "
    value, _ = await _any_hcaptcha_frame(page, script)
    return bool(value)

async def _click_menu_via_cdp(page):
    from truedriver import cdp
    try:
        await page.send(cdp.dom.enable())
        search_id, count = await page.send(cdp.dom.perform_search('#menu-info', include_user_agent_shadow_dom=True))
    except Exception:
        return False
    if not count:
        return False
    try:
        try:
            pass
        finally:
            node_ids = await page.send(cdp.dom.get_search_results(search_id, 0, 1))
    finally:
        try:
            await page.send(cdp.dom.discard_search_results(search_id))
        except Exception:
            pass
        for node_id in node_ids:
            try:
                quads = await page.send(cdp.dom.get_content_quads(node_id=node_id))
            except Exception:
                continue
            for quad in quads or []:
                center = _quad_center(list(quad))
                if center:
                    px, py = center
                    emit('info', captcha_log_source(), f'Clicking hCaptcha Γï« menu (CDP) at ({px:.0f}, {py:.0f})')
                    from discord_register import click_page_point
                    await click_page_point(page, px, py)
                    await _sleep(0.75)

async def _click_hcaptcha_menu(page):
    if await _hcaptcha_widget_menu_open(page):
        return True
    for frame in sorted(await _hcaptcha_frames(page), key=_frame_sort_key, reverse=True):
        has_button = await _eval_on_frame(page, frame, _HAS_MENU_BUTTON_SCRIPT)
        if not has_button:
            continue
        if not await _eval_on_frame(page, frame, _CLICK_MENU_SCRIPT):
            continue
        emit('info', captcha_log_source(), 'Clicked hCaptcha Γï« menu (iframe JS)')
        await _sleep(0.55)
        return True
    if await _click_challenge_footer_points(page):
        await _sleep(0.55)
        if await _hcaptcha_widget_menu_open(page):
            return True
    if await _click_menu_via_cdp(page):
        return True
    return False

async def _ensure_hcaptcha_menu_open(page):
    if not await _hcaptcha_oopif_mode(page):
        if await _hcaptcha_widget_menu_open(page):
            return True
    for _ in range(6):
        if await _challenge_ui_ready(page):
            break
        await _try_click_checkbox(page)
        await _sleep(0.85)
    await _click_hcaptcha_menu_button(page)
    await _sleep(0.45)
    if await _hcaptcha_oopif_mode(page):
        return True
    return await _hcaptcha_widget_menu_open(page)

async def _hcaptcha_widget_menu_open(page):
    value, _frame = await _any_hcaptcha_frame(page, _MENU_OPEN_SCRIPT)
    return bool(value)

async def _accessibility_challenge_offered(page):
    value, _frame = await _any_hcaptcha_frame(page, _ACCESSIBILITY_CHALLENGE_OFFERED_SCRIPT)
    return bool(value)

async def _hcaptcha_menu_dropdown_visible(page):
    return await _hcaptcha_widget_menu_open(page)

async def _menu_anchor_point(page):
    rect = await _challenge_iframe_rect(page)
    if not (isinstance(rect, dict) and rect.get('w')):
        return
    x0 = float(rect['x'])
    y0 = float(rect['y'])
    w = float(rect['w'])
    h = float(rect['h'])
    return {'menu_x': x0 + max(28, w * 0.07), 'menu_y': y0 + h - max(24, h * 0.075), 'w': w, 'h': h}

ACCESSIBILITY_CHALLENGE_LABEL = 'accessibility challenge'

async def _accessibility_via_ax_tree(page):
    from truedriver import cdp
    try:
        await page.send(cdp.accessibility.enable())
        tree = await page.send(cdp.accessibility.get_full_ax_tree())
    except Exception:
        return False
    blob = str(tree).lower()
    if 'textbox' not in blob:
        return False
    markers = ('accessibility challenge', 'please answer', 'answer the following', 'hcaptcha accessibility')
    if any((m in blob for m in markers)):
        return True
    if 'hcaptcha' in blob and 'textbox' in blob and 'click on' not in blob:
        return True
    return False

async def _accessibility_mode_active(page):
    if await _hcaptcha_oopif_mode(page):
        if await _accessibility_via_ax_tree(page):
            return True
    state = await _read_challenge_state(page)
    prompt = str(state.get('prompt') or '').strip()
    options = state.get('options') or []
    if _is_accessibility_text_round(prompt, options):
        return True
    if prompt and not _is_visual_hcaptcha_prompt(prompt):
        return True
    for frame in sorted(await _hcaptcha_frames(page), key=_frame_sort_key, reverse=True):
        has_field = await _eval_on_frame(page, frame, '!!document.querySelector(\'input[type="text"]:not([type="hidden"])\')')
        if has_field:
            return True
    return False

_ACCESSIBILITY_ROW_XPATH = '/html/body/div/div[3]/div[2]/div[1]/div[2]'
_ACCESSIBILITY_ROW_LOCAL = "\n(() => {\n  const xpath = '/html/body/div/div[3]/div[2]/div[1]/div[2]';\n  const boxOf = (el) => {\n    if (!el || !el.getBoundingClientRect) return null;\n    const r = el.getBoundingClientRect();\n    if (r.width < 8 || r.height < 8) return null;\n    return {\n      x: r.left + r.width / 2,\n      y: r.top + r.height / 2,\n      w: r.width,\n      h: r.height,\n      id: el.id || '',\n      text: String(el.innerText || el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim().slice(0, 80),\n    };\n  };\n  const byId = document.getElementById('text_challenge');\n  const idBox = boxOf(byId);\n  if (idBox) return Object.assign({ via: '#text_challenge' }, idBox);\n  let byXpath = null;\n  try {\n    byXpath = document.evaluate(\n      xpath, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null\n    ).singleNodeValue;\n  } catch (e) {}\n  const xpathBox = boxOf(byXpath);\n  if (xpathBox) return Object.assign({ via: 'xpath' }, xpathBox);\n  return null;\n})()\n"
_CLICK_ACCESSIBILITY_ROW_JS = "\n(() => {\n  const xpath = '/html/body/div/div[3]/div[2]/div[1]/div[2]';\n  let el = document.getElementById('text_challenge');\n  if (!el) {\n    try {\n      el = document.evaluate(\n        xpath, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null\n      ).singleNodeValue;\n    } catch (e) {}\n  }\n  if (!el) return false;\n  el.scrollIntoView({ block: 'center', inline: 'nearest' });\n  if (el.focus) el.focus();\n  return true;\n})()\n"

async def _iframe_viewport_rect(page, frame):
    '''Viewport rect of the <iframe> element that owns this frame.'''

    from truedriver import cdp
    try:
        await page.send(cdp.dom.enable())
        backend_id, _node_id = await page.send(cdp.dom.get_frame_owner(frame.id_))
        remote = await page.send(cdp.dom.resolve_node(backend_node_id=backend_id))
        if remote is None or not remote.object_id:
            return
        result, errors = await page.send(cdp.runtime.call_function_on(function_declaration='function(){const r=this.getBoundingClientRect();return {x:r.left,y:r.top,w:r.width,h:r.height};}', object_id=remote.object_id, return_by_value=True))
        if errors or result is None or not isinstance(result.value, dict):
            return
    except Exception:
        return
    return result.value

async def _local_to_page_point(page, frame, local_x, local_y):
    """Add each ancestor iframe's viewport position. Row coords are iframe-local."""

    origin_x = 0.0
    origin_y = 0.0
    current = frame
    for _ in range(6):
        parent_id = getattr(current, 'parent_id', None)
        if not parent_id:
            break
        rect = await _iframe_viewport_rect(page, current)
        if not isinstance(rect, dict) or rect.get('x') is None:
            origin_x = 0.0
            origin_y = 0.0
            break
        origin_x += float(rect['x'])
        origin_y += float(rect['y'])
        parent = await _frame_by_id(page, parent_id)
        if parent is None:
            break
        current = parent
    if origin_x == 0.0 and origin_y == 0.0:
        fallback = await _challenge_iframe_rect(page)
        if isinstance(fallback, dict) and fallback.get('x') is not None:
            origin_x = float(fallback['x'])
            origin_y = float(fallback['y'])
    return origin_x + float(local_x), origin_y + float(local_y)

def _quad_center(quad):
    if not quad or len(quad) < 8:
        return
    xs = [float(quad[i]) for i in (0, 2, 4, 6)]
    ys = [float(quad[i]) for i in (1, 3, 5, 7)]
    return sum(xs) / 4, sum(ys) / 4

async def _accessibility_row_gone(page):
    for frame in sorted(await _hcaptcha_frames(page), key=_frame_sort_key, reverse=True):
        still = await _eval_on_frame(page, frame, "(() => { const el = document.getElementById('text_challenge'); if (!el) return false; const r = el.getBoundingClientRect(); return r.width > 8 && r.height > 8; })()")
        if still:
            return False
    return True

async def _accessibility_activated(page):
    if await _accessibility_mode_active(page):
        return True
    if await _accessibility_row_gone(page):
        if not await _hcaptcha_widget_menu_open(page):
            return True
    return False

async def _trusted_click(page, x, y):
    from discord_register import click_page_point
    await click_page_point(page, float(x), float(y))
    await _sleep(1.1)
    return await _accessibility_activated(page)

async def _click_text_challenge_via_cdp_quads(page):
    '''Page-viewport coords from DOM.getContentQuads (no iframe offset math).'''

    from truedriver import cdp
    queries = ('#text_challenge', '//*[@id="text_challenge"]')
    try:
        await page.send(cdp.dom.enable())
        await page.send(cdp.dom.get_document(depth=-1, pierce=True))
    except Exception:
        return False
    for query in queries:
        try:
            search_id, count = await page.send(cdp.dom.perform_search(query, include_user_agent_shadow_dom=True))
        except Exception:
            continue
        if not count:
            continue
        try:
            try:
                pass
            finally:
                node_ids = await page.send(cdp.dom.get_search_results(search_id, 0, min(int(count), 8)))
        finally:
            try:
                await page.send(cdp.dom.discard_search_results(search_id))
            except Exception:
                pass
            for node_id in node_ids:
                try:
                    await page.send(cdp.dom.scroll_into_view_if_needed(node_id=node_id))
                except Exception:
                    pass
                try:
                    quads = await page.send(cdp.dom.get_content_quads(node_id=node_id))
                except Exception:
                    try:
                        model = await page.send(cdp.dom.get_box_model(node_id=node_id))
                        quads = [list(model.border or model.content or [])]
                    except Exception:
                        pass
                if quads:
                    for quad in quads:
                        center = _quad_center(list(quad))
                        if center:
                            px, py = center
                            emit('info', captcha_log_source(), f'Clicking #text_challenge (CDP quads, {query}) at ({px:.0f}, {py:.0f})')
                            if await _trusted_click(page, px, py):
                                pass
        return True
        for dy in (0, -6, 6, -12):
            if not dy:
                continue
            if await _trusted_click(page, px, py + dy):
                return True
        continue
        continue
        continue
    return False

async def _keyboard_select_accessibility_row(page, frame):
    from truedriver import cdp
    focused_row = await _eval_on_frame(page, frame, '\n        (() => {\n          const findId = (root) => {\n            if (!root) return null;\n            try {\n              const el = root.querySelector(\'#text_challenge\');\n              if (el) {\n                const r = el.getBoundingClientRect();\n                if (r.width >= 2 && r.height >= 2) return el;\n              }\n            } catch (e) {}\n            for (const host of root.querySelectorAll(\'*\')) {\n              if (host.shadowRoot) {\n                const nested = findId(host.shadowRoot);\n                if (nested) return nested;\n              }\n            }\n            return null;\n          };\n          const row = findId(document);\n          if (row && row.focus) row.focus();\n          if (row) return true;\n          const LABEL = \'Accessibility Challenge\';\n          const norm = (value) => String(value || \'\').replace(/\\s+/g, \' \').trim();\n          const find = (root) => {\n            if (!root) return null;\n            for (const el of root.querySelectorAll(\'[role="menuitem"], button, a, li, div, span, p\')) {\n              if (norm(el.innerText || el.textContent) !== LABEL) continue;\n              const r = el.getBoundingClientRect();\n              if (r.width >= 2 && r.height >= 2) return el;\n            }\n            for (const host of root.querySelectorAll(\'*\')) {\n              if (host.shadowRoot) {\n                const nested = find(host.shadowRoot);\n                if (nested) return nested;\n              }\n            }\n            return null;\n          };\n          const byLabel = find(document);\n          if (byLabel && byLabel.focus) byLabel.focus();\n          return !!byLabel;\n        })()\n        ')
    async def key(name, code, key_code):
        await page.send(cdp.input_.dispatch_key_event('keyDown', key=name, code=code, windows_virtual_key_code=key_code, native_virtual_key_code=key_code))
        await page.send(cdp.input_.dispatch_key_event('keyUp', key=name, code=code, windows_virtual_key_code=key_code, native_virtual_key_code=key_code))

    if focused_row:
        emit('info', captcha_log_source(), 'Accessibility Challenge via Enter on focused row')
        await key('Enter', 'Enter', 13)
        await _sleep(0.65)
        if await _accessibility_mode_active(page):
            return True
    await _eval_on_frame(page, frame, "(() => { const m = document.querySelector('#menu-info, #info, button.info'); if (m && m.focus) m.focus(); return !!m; })()")
    for down_count in (2, 1, 3):
        emit('info', captcha_log_source(), f'Accessibility Challenge via keyboard ({down_count}× Γåô + Enter)')
        for _ in range(down_count):
            await key('ArrowDown', 'ArrowDown', 40)
            await _sleep(0.07)
        await key('Enter', 'Enter', 13)
        await _sleep(0.65)
        if await _accessibility_mode_active(page):
            return True
    return False

async def _click_accessibility_challenge_item(page):
    if await _click_text_challenge_via_cdp_quads(page):
        emit('info', captcha_log_source(), 'Activated Accessibility Challenge (CDP quads)')
        return True
    found = False
    target_frame = None
    for frame in sorted(await _hcaptcha_frames(page), key=_frame_sort_key, reverse=True):
        local = await _eval_on_frame(page, frame, _ACCESSIBILITY_ROW_LOCAL)
        if not isinstance(local, dict) or local.get('x') is None:
            continue
        found = True
        target_frame = frame
        page_x, page_y = await _local_to_page_point(page, frame, local['x'], local['y'])
        via = local.get('via') or 'row'
        label = local.get('text') or 'Accessibility Challenge'
        emit('info', captcha_log_source(), f'Clicking {label} ({via} {float(local['w']):.0f}×{float(local['h']):.0f}) at ({page_x:.0f}, {page_y:.0f})')
        for dy in (0, -8, 8):
            if not await _trusted_click(page, page_x, page_y + dy):
                continue
            emit('info', captcha_log_source(), 'Activated Accessibility Challenge')
            return True
        continue
    if found:
        if target_frame is not None:
            await _eval_on_frame(page, target_frame, _CLICK_ACCESSIBILITY_ROW_JS)
            await _sleep(0.15)
            if await _keyboard_select_accessibility_row(page, target_frame):
                emit('info', captcha_log_source(), 'Activated Accessibility Challenge (keyboard)')
                return True
    if not found:
        emit('warning', captcha_log_source(), 'Menu is open but #text_challenge was not found')
    return False

async def _open_accessibility_challenge(page):
    await page.switch_to_main_frame()
    oopif = await _hcaptcha_oopif_mode(page)
    if oopif:
        emit('info', captcha_log_source(), 'hCaptcha OOPIF — coordinate menu + Accessibility Challenge row')
        if await _click_accessibility_row_coordinates(page):
            await _sleep(1.0)
            return True
        await _click_hcaptcha_menu_button(page)
        await _sleep(0.5)
        if await _click_accessibility_row_coordinates(page):
            await _sleep(1.0)
            return True
        emit('warning', captcha_log_source(), 'Could not activate Accessibility Challenge (coordinate path)')
        return False
    if not await _ensure_hcaptcha_menu_open(page):
        emit('warning', captcha_log_source(), 'Could not open the hCaptcha Γï« menu — try opening it once manually')
        return False
    emit('info', captcha_log_source(), 'hCaptcha menu open — clicking #text_challenge')
    if await _click_accessibility_challenge_item(page):
        emit('info', captcha_log_source(), 'Activated Accessibility Challenge')
        await _sleep(1.2)
        return True
    emit('warning', captcha_log_source(), 'Could not activate Accessibility Challenge — click that menu row once manually')
    return False

async def _try_click_checkbox(page):
    if await _hcaptcha_oopif_mode(page):
        from discord_register import click_page_point
        rect = await _challenge_iframe_rect(page)
        if isinstance(rect, dict) and rect.get('w'):
            x0 = float(rect['x'])
            y0 = float(rect['y'])
            w = float(rect['w'])
            h = float(rect['h'])
            await click_page_point(page, x0 + w * 0.12, y0 + min(48.0, h * 0.12))
            await _sleep(0.9)
            return True
    script = '(() => { const b = document.querySelector(\'#checkbox, [role="checkbox"]\'); if (!b) return false; b.click(); return true; })()'
    for frame in sorted(await _hcaptcha_frames(page), key=_frame_sort_key, reverse=True):
        try:
            clicked = await _eval_on_frame(page, frame, script)
        except Exception:
            continue
        if not clicked:
            continue
        await _sleep(1.0)
        return True
    return False

async def _read_challenge_state(page):
    for frame in sorted(await _hcaptcha_frames(page), key=_frame_sort_key, reverse=True):
        try:
            state = await _eval_on_frame(page, frame, _EXTRACT_CHALLENGE_STATE)
        except Exception:
            continue
        if not isinstance(state, dict):
            continue
        if state.get('prompt') or state.get('options'):
            prompt = str(state.get('prompt') or '').strip()
            options = state.get('options') or []
            if prompt or len(options) > 1:
                return state
                return {}
                continue
                continue

async def _submit_answer_in_frame(page, answer):
    arg = json.dumps(str(answer))
    click_js = f'({_CLICK_ANSWER_SCRIPT})({arg})'
    type_js = f'({_TYPE_ANSWER_SCRIPT})({arg})'
    for frame in sorted(await _hcaptcha_frames(page), key=_frame_sort_key, reverse=True):
        try:
            if await _eval_on_frame(page, frame, click_js):
                await _sleep(0.3)
                await _eval_on_frame(page, frame, _CLICK_NEXT_SCRIPT)
                return True
        except Exception:
            continue
        try:
            if await _eval_on_frame(page, frame, type_js):
                await _sleep(0.3)
                await _eval_on_frame(page, frame, _CLICK_NEXT_SCRIPT)
                return True
        except Exception:
            continue
    return False

async def solve_hcaptcha_with_openrouter(page, *, timeout=420, context='registration'):
    emit('info', captcha_log_source(), f'hCaptcha ({context}) — accessibility + OpenRouter (multi-round)')
    deadline = time.monotonic() + timeout
    await page.switch_to_main_frame()
    await _try_click_checkbox(page)
    last_prompt = ''
    round_index = 0
    last_menu_attempt = 0.0
    while time.monotonic() < deadline:
        _check_stop()
        if not await captcha_still_visible(page):
            emit('success', captcha_log_source(), f'hCaptcha cleared ({context})')
            return
        state = await _read_challenge_state(page)
        prompt = str(state.get('prompt') or '').strip()
        options = state.get('options') or []
        if not _is_accessibility_text_round(prompt, options):
            now = time.monotonic()
            if now - last_menu_attempt >= 4.0:
                last_menu_attempt = now
                await _open_accessibility_challenge(page)
            await _sleep(1.2)
            continue
        if prompt and prompt == last_prompt:
            await _sleep(1.0)
            continue
        last_prompt = prompt
        round_index += 1
        emit('info', captcha_log_source(), f'Question round {round_index} → OpenRouter')
        try:
            answer = await asyncio.to_thread(answer_accessibility_question, prompt, options if options else None)
        except OpenRouterError as error:
            raise RuntimeError(str(error)) from error
        emit('info', captcha_log_source(), f'Answer: {answer[:96]}')
        if not await _submit_answer_in_frame(page, answer):
            emit('warning', captcha_log_source(), 'Could not apply answer — re-reading challenge')
            await _sleep(1.5)
            continue
        await _sleep(2.0)
        last_prompt = ''
        if not await captcha_still_visible(page):
            emit('success', captcha_log_source(), f'Cleared after {round_index} round(s)')
            return
        emit('info', captcha_log_source(), 'Another hCaptcha round may be showing')
    raise RuntimeError(f'hCaptcha OpenRouter solver timed out ({int(timeout)}s).')

# WARNING: Decompyle incomplete
