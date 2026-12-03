import time
from discord_register import emit

class FingerprintCapture:
    def __init__(self):
        self.fingerprint = None
        self._page = None

    @staticmethod
    def _extract(headers):
        if not headers:
            return
        try:
            items = headers.items() if hasattr(headers, 'items') else headers
            for key, value in items:
                if str(key).lower() == 'x-fingerprint':
                    text = str(value).strip()
                    if not text:
                        continue
                    return text
            return
        except Exception:
            pass

    def _on_request(self, event):
        found = self._extract(getattr(event.request, 'headers', None))
        if found:
            self.fingerprint = found

    def _on_request_extra(self, event):
        found = self._extract(getattr(event, 'headers', None))
        if found:
            self.fingerprint = found

    def _on_response(self, event):
        found = self._extract(getattr(event.response, 'headers', None))
        if found:
            self.fingerprint = found

    async def start(self, page):
        from truedriver import cdp
        self._page = page
        self.fingerprint = None
        await page.send(cdp.network.enable())
        page.add_handler(cdp.network.RequestWillBeSent, self._on_request)
        page.add_handler(cdp.network.RequestWillBeSentExtraInfo, self._on_request_extra)
        page.add_handler(cdp.network.ResponseReceived, self._on_response)

    async def stop(self):
        if not self._page:
            return
        from truedriver import cdp
        self._page.remove_handlers(cdp.network.RequestWillBeSent, self._on_request)
        self._page.remove_handlers(cdp.network.RequestWillBeSentExtraInfo, self._on_request_extra)
        self._page.remove_handlers(cdp.network.ResponseReceived, self._on_response)
        self._page = None

    async def wait_for_value(self, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.fingerprint:
                return self.fingerprint
            await __import__('asyncio').sleep(0.35)
        return self.fingerprint


