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
        text: str | None = None,
        url: str = "",
    ) -> None:
        self._response = response
        self._payload = payload
        self._text = text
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

    @property
    def text(self) -> str:
        if self._text is not None:
            return self._text
        if self._response is None:
            return ""
        return self._response.text()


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
                "Accept": "application/json, text/html, text/plain, */*",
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

    def get_html(self, url: str, timeout: int | None = None, referer: str | None = None) -> HttpResponse:
        """Load a page in Chromium and return HTML (needed for Cloudflare-fronted sites)."""
        context = self._ensure_started()
        timeout_ms = (timeout * 1000) if timeout is not None else self.timeout_ms
        page = context.new_page()
        try:
            kwargs: dict[str, Any] = {"wait_until": "domcontentloaded", "timeout": timeout_ms}
            if referer:
                kwargs["referer"] = referer
            response = page.goto(url, **kwargs)
            # Give managed challenges / late tiles a short window.
            page.wait_for_timeout(min(5000, timeout_ms))
            status = response.status if response is not None else 0
            title = (page.title() or "").lower()
            html = page.content()
            if "just a moment" in title or "cf-chl" in html[:4000]:
                return HttpResponse(status_code=403, text=html, url=page.url)
            return HttpResponse(status_code=status, text=html, url=page.url)
        except PlaywrightError:
            return HttpResponse(status_code=0, text="", url=url)
        finally:
            page.close()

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
