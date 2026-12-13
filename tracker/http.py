"""Playwright Chromium-backed HTTP client for retailer API calls."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import (
    APIResponse,
    Browser,
    BrowserContext,
    Error as PlaywrightError,
    Playwright,
    sync_playwright,
)


class HttpResponse:
    """Minimal response wrapper matching the bits of curl_cffi used by adapters."""

    def __init__(
        self,
        response: APIResponse | None = None,
        *,
        status_code: int | None = None,
        payload: Any = None,
        url: str = "",
    ) -> None:
        self._response = response
        self._payload = payload
        self._url = url or (response.url if response is not None else "")
        self.status_code = status_code if status_code is not None else (response.status if response else 0)

    def raise_for_status(self) -> None:
        if self.status_code >= 400 or self.status_code == 0:
            raise RuntimeError(f"HTTP {self.status_code} for {self._url}")

    def json(self) -> Any:
        if self._payload is not None:
            return self._payload
        if self._response is None:
            return {}
        return self._response.json()


class PlaywrightSession:
    """Persistent Chromium request context used like a requests Session."""

    def __init__(self, timeout_s: int = 15, headless: bool = True) -> None:
        self.timeout_ms = timeout_s * 1000
        self.headless = headless
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None

    def _ensure_started(self) -> BrowserContext:
        if self._context is not None:
            return self._context

        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(headless=self.headless)
        self._context = self._browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            locale="en-CA",
            extra_http_headers={
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-CA,en;q=0.9",
            },
        )
        return self._context

    def get(self, url: str, timeout: int | None = None, referer: str | None = None) -> HttpResponse:
        context = self._ensure_started()
        timeout_ms = (timeout * 1000) if timeout is not None else self.timeout_ms
        headers = {"Referer": referer} if referer else None
        try:
            response = context.request.get(url, timeout=timeout_ms, headers=headers)
            return HttpResponse(response)
        except PlaywrightError:
            # Chromium can fail hard on some retailer edges (timeouts / HTTP2 errors).
            return HttpResponse(status_code=0, payload={}, url=url)

    def close(self) -> None:
        if self._context is not None:
            self._context.close()
            self._context = None
        if self._browser is not None:
            self._browser.close()
            self._browser = None
        if self._playwright is not None:
            self._playwright.stop()
            self._playwright = None

    def __enter__(self) -> PlaywrightSession:
        self._ensure_started()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
