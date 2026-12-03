'''Set Discord profile picture through User Settings (browser UI).'''

from __future__ import annotations
import asyncio
import pathlib
import time
from discord_register import emit, evaluate_js

async def _sleep(seconds: 'float') -> 'None':
    from discord_register import _sleep as discord_sleep
    await discord_sleep(seconds)

async def _check_stop() -> 'None':
    from session_control import should_stop
    from discord_register import SessionStopped
    if should_stop():
        raise SessionStopped('Stopped by user')

async def resolve_avatar_image_path(page, profile_pics_folder: 'str') -> 'pathlib.Path':
    folder = str(profile_pics_folder or '').strip()
    if folder:
        from profile_humanize import pick_random_image
        image = pick_random_image(folder)
        if not image:
            raise RuntimeError('No profile images found in the selected folder.')
        emit('info', 'HUMANIZE', f'Using local profile picture ({image.name})')
        return image
    from random_avatar_fetch import fetch_random_avatar_image
    return await fetch_random_avatar_image(page)

async def _profile_editor_visible(page) -> 'bool':
    result = await evaluate_js(page, "\n        (() => {\n          const text = ((document.body && document.body.innerText) || '').toLowerCase();\n          return text.includes('avatar & decoration')\n            || text.includes('main profile')\n            || text.includes('change avatar')\n            || text.includes('select an image');\n        })()\n        ")
    return bool(result)

async def _open_user_settings(page) -> 'None':
    from phone_verify import _click_user_settings_gear, wait_for_settings_panel
    from server_join import dismiss_post_verify_modals
    await dismiss_post_verify_modals(page, attempts=2)
    emit('info', 'HUMANIZE', 'Opening User Settings for profile picture')
    if not await _click_user_settings_gear(page):
        raise RuntimeError('Could not open User Settings (gear icon).')
    await wait_for_settings_panel(page, timeout=90)

async def _open_profiles_editor(page) -> 'None':
    from phone_verify import click_by_text
    for label in ('Profiles', 'Edit Profiles'):
        if not await click_by_text(page, label, timeout=8):
            continue
        await _sleep(1.0)
        break
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        await _check_stop()
        if await _profile_editor_visible(page):
            return
        await _sleep(0.6)
    raise RuntimeError('Discord profile editor did not open (Profiles / Edit Profiles).')

async def _click_profile_avatar_trigger(page) -> 'bool':
    clicked = await evaluate_js(page, '\n        (() => {\n          const isVisible = (el) => {\n            if (!el) return false;\n            const r = el.getBoundingClientRect();\n            return r.width > 36 && r.height > 36;\n          };\n          const tryClick = (el) => {\n            if (!el || !isVisible(el)) return false;\n            el.scrollIntoView({ block: \'center\' });\n            el.click();\n            return true;\n          };\n          for (const btn of document.querySelectorAll(\'button,[role="button"]\')) {\n            const aria = (btn.getAttribute(\'aria-label\') || \'\').toLowerCase();\n            if (aria.includes(\'change avatar\') || aria.includes(\'edit avatar\')) {\n              if (tryClick(btn)) return true;\n            }\n          }\n          for (const img of document.querySelectorAll(\'img\')) {\n            if (!isVisible(img)) continue;\n            const w = img.getBoundingClientRect().width;\n            if (w < 56 || w > 220) continue;\n            const parentBtn = img.closest(\'button,[role="button"]\');\n            if (tryClick(parentBtn || img)) return true;\n          }\n          return false;\n        })()\n        ')
    if clicked:
        await _sleep(0.8)
    return bool(clicked)

async def _wait_for_text(page, snippet: 'str', timeout: 'float'=45) -> 'bool':
    want = snippet.lower()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await _check_stop()
        text = str(await evaluate_js(page, "document.body ? document.body.innerText : ''") or '').lower()
        if want in text:
            return True
        await _sleep(0.45)
    return False

async def _click_upload_image_with_file(page, image_path: 'pathlib.Path') -> 'None':
    from truedriver import cdp
    path_str = str(image_path.resolve())
    if not image_path.is_file():
        raise RuntimeError(f'Profile image not found: {image_path}')
    done = asyncio.Event()
    handler_error = []
    async def on_file_chooser(event: 'cdp.page.FileChooserOpened') -> 'None':
        try:
            if event.backend_node_id is None:
                raise RuntimeError('File chooser had no backend node id.')
            await page.send(cdp.dom.set_file_input_files(files=[path_str], backend_node_id=event.backend_node_id))
            done.set()
        except Exception as error:
            handler_error.append(error)
            done.set()

    page.add_handler(cdp.page.FileChooserOpened, on_file_chooser)
    await page.send(cdp.page.set_intercept_file_chooser_dialog(True))
    try:
        from phone_verify import click_by_text
        if not await click_by_text(page, 'Upload Image', timeout=12):
            raise RuntimeError('Could not click "Upload Image" in the avatar picker.')
        try:
            await asyncio.wait_for(done.wait(), timeout=35)
        except asyncio.TimeoutError:
            inputs = await page.query_selector_all('input[type="file"]')
            for element in inputs or []:
                try:
                    visible = await element.apply('(el) => !!(el.offsetParent || el.getClientRects().length)')
                except Exception:
                    visible = True
                if not visible:
                    continue
                await element.send_file(path_str)
                done.set()
                break
            if not done.is_set():
                raise RuntimeError('File upload dialog did not accept the profile picture.')
            try:
                pass
            finally:
                page.remove_handlers(cdp.page.FileChooserOpened, on_file_chooser)
                await page.send(cdp.page.set_intercept_file_chooser_dialog(False))
        if handler_error:
            raise handler_error[0]
    finally:
        page.remove_handlers(cdp.page.FileChooserOpened, on_file_chooser)
        await page.send(cdp.page.set_intercept_file_chooser_dialog(False))

async def _click_apply_on_crop_modal(page) -> 'None':
    from phone_verify import click_by_text
    if not await _wait_for_text(page, 'edit image', timeout=40):
        raise RuntimeError('Discord did not show the Edit Image preview.')
    if not await click_by_text(page, 'Apply', timeout=20):
        raise RuntimeError('Could not click "Apply" on the avatar preview.')
    await _sleep(1.0)

async def _click_save_profile_changes(page) -> 'None':
    clicked = await evaluate_js(page, "\n        (() => {\n          const isVisible = (el) => {\n            if (!el) return false;\n            const r = el.getBoundingClientRect();\n            return r.width > 8 && r.height > 8;\n          };\n          const body = (document.body && document.body.innerText) ? document.body.innerText : '';\n          if (!body.toLowerCase().includes('save your changes')) return false;\n          for (const btn of document.querySelectorAll('button')) {\n            if (!isVisible(btn)) continue;\n            const label = (btn.innerText || btn.textContent || '').trim();\n            if (label === 'Save') {\n              btn.click();\n              return true;\n            }\n          }\n          return false;\n        })()\n        ")
    if not clicked:
        from phone_verify import click_by_text
        if not await click_by_text(page, 'Save', timeout=15):
            raise RuntimeError('Could not click "Save" to apply profile changes.')
    await _sleep(1.5)

async def set_profile_avatar_via_ui(page, image_path: 'pathlib.Path') -> 'None':
    '''User Settings → Profiles → Change Avatar → upload → Apply → Save.'''

    image_path = pathlib.Path(image_path)
    await _open_user_settings(page)
    await _open_profiles_editor(page)
    if not await _click_profile_avatar_trigger(page):
        raise RuntimeError('Could not click the profile avatar to change it.')
    from phone_verify import click_by_text
    if not await click_by_text(page, 'Change Avatar', timeout=12):
        if not await _wait_for_text(page, 'select an image', timeout=8):
            raise RuntimeError('Could not open "Change Avatar" menu.')
    if not await _wait_for_text(page, 'select an image', timeout=25):
        raise RuntimeError('Avatar picker ("Select an Image") did not appear.')
    await _click_upload_image_with_file(page, image_path)
    await _click_apply_on_crop_modal(page)
    await _click_save_profile_changes(page)
    emit('success', 'HUMANIZE', 'Profile picture saved in Discord settings')

async def apply_profile_avatar_if_enabled(page, *, enabled: 'bool', profile_pics_folder: 'str'='') -> 'str':
    '''Returns saved image file name, or empty string if skipped.'''

    if not enabled:
        return ''
    image_path = await resolve_avatar_image_path(page, profile_pics_folder)
    await set_profile_avatar_via_ui(page, image_path)
    return image_path.name

