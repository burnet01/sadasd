'''Capture Discord user token from API Authorization headers (avoids heavy client JS).'''

from __future__ import annotations
import time
from discord_register import emit

def _token_from_authorization(value: 'str') -> 'str':
    text = str(value or '').strip().strip('"')
    if not text:
        return ''
    if text.lower().startswith('bearer '):
        text = text[7:].strip()
    if len(text) > 50 and '.' in text:
        return text
    return ''

def _scan_headers(headers) -> 'str':
    if not headers:
        return ''
    try:
        items = headers.items() if hasattr(headers, 'items') else headers
        for key, value in items:
            if str(key).lower() == 'authorization':
                token = _token_from_authorization(value)
                if not token:
                    continue
                return token
    except Exception:
        pass
    return ''

class DiscordTokenCapture:
    def __init__(self):
        self.token = ''
        self._page = None
        self._enabled = False

    def _remember(self, token: 'str') -> 'None':
        token = str(token or '').strip()
        if token:
            if len(token) > 50:
                self.token = token

    def _on_request(self, event) -> 'None':
        request = getattr(event, 'request', None)
        if not request:
            return
        url = str(getattr(request, 'url', '') or '')
        if 'discord.com/api' not in url and 'discordapp.com/api' not in url:
            return
        found = _scan_headers(getattr(request, 'headers', None))
        if found:
            self._remember(found)

    def _on_request_extra(self, event) -> 'None':
        found = _scan_headers(getattr(event, 'headers', None))
        if found:
            self._remember(found)

    async def start(self, page) -> 'None':
        from truedriver import cdp
        if self._page is page and self._enabled:
            return
        self._page = page
        self.token = ''
        await page.send(cdp.network.enable())
        page.add_handler(cdp.network.RequestWillBeSent, self._on_request)
        page.add_handler(cdp.network.RequestWillBeSentExtraInfo, self._on_request_extra)
        self._enabled = True

    async def stop(self) -> 'None':
        if not self._page or not self._enabled:
            return
        from truedriver import cdp
        self._page.remove_handlers(cdp.network.RequestWillBeSent, self._on_request)
        self._page.remove_handlers(cdp.network.RequestWillBeSentExtraInfo, self._on_request_extra)
        self._page = None
        self._enabled = False

    async def wait_for_value(self, timeout=90) -> 'str':
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.token:
                return self.token
            await __import__('asyncio').sleep(0.35)
        return self.token


