"""Stealth Chromium HTML fetcher for Cloudflare-protected retailer pages."""

from __future__ import annotations

import time
from typing import Any

from tracker.http import HttpResponse


class StealthHtmlSession:
    """Persistent Scrapling StealthySession (Patchright Chromium + Turnstile solver)."""

    def __init__(
        self,
        timeout_s: int = 90,
        headless: bool = True,
        min_interval_s: float = 2.5,
    ) -> None:
        self.timeout_ms = timeout_s * 1000
        self.headless = headless
        self.min_interval_s = min_interval_s
        self._session: Any = None
        self._warmed = False
        self._last_fetch_at = 0.0

    def _ensure_started(self) -> Any:
        if self._session is not None:
            return self._session

        from scrapling.fetchers import StealthySession

        # RONA sits behind Cloudflare + DataDome; headed real Chrome scores much better.
        self._session = StealthySession(
            headless=self.headless,
            solve_cloudflare=True,
            real_chrome=True,
            timeout=self.timeout_ms,
            locale="en-CA",
            disable_resources=False,
            google_search=True,
            hide_canvas=True,
            allow_webgl=True,
        )
        self._session.__enter__()
        return self._session

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_fetch_at
        if self._last_fetch_at and elapsed < self.min_interval_s:
            time.sleep(self.min_interval_s - elapsed)

    def warm(self, url: str) -> HttpResponse:
        """Hit a soft landing page once so Cloudflare cookies are established."""
        session = self._ensure_started()
        self._throttle()
        page = session.fetch(url, solve_cloudflare=True, wait=1500)
        self._last_fetch_at = time.monotonic()
        self._warmed = True
        html = _response_html(page)
        return HttpResponse(status_code=int(page.status), text=html, url=getattr(page, "url", url))

    def get_html(self, url: str, referer: str | None = None) -> HttpResponse:
        session = self._ensure_started()
        if not self._warmed and referer:
            self.warm(referer)

        target_html = {"value": ""}

        def _after_nav(page: Any) -> Any:
            try:
                page.wait_for_selector("div.product-tile", timeout=20000)
            except Exception:
                page.wait_for_timeout(1500)
            target_html["value"] = page.content()
            return page

        self._throttle()
        fetch_kwargs: dict[str, Any] = {
            "solve_cloudflare": True,
            "page_action": _after_nav,
            "wait": 800,
        }
        if referer:
            fetch_kwargs["extra_headers"] = {"Referer": referer}
        page = session.fetch(url, **fetch_kwargs)
        self._last_fetch_at = time.monotonic()

        html = target_html["value"] or _response_html(page)
        status = int(page.status)
        title = ""
        try:
            title = (page.css("title::text").get() or "").lower()
        except Exception:
            title = ""

        # Real bot challenges.
        if status in (0, 403) or "just a moment" in title or "cf-chl" in html[:4000]:
            return HttpResponse(status_code=403 if status == 200 else (status or 403), text=html, url=url)

        # Exact-SKU searches often 200-redirect to a product page (no tiles). That is not a block.
        return HttpResponse(status_code=status, text=html, url=url)

    def close(self) -> None:
        if self._session is not None:
            try:
                self._session.__exit__(None, None, None)
            except Exception:
                pass
            self._session = None
            self._warmed = False

    def __enter__(self) -> StealthHtmlSession:
        self._ensure_started()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def _response_html(page: Any) -> str:
    html = getattr(page, "html_content", None)
    if html is None:
        body = getattr(page, "body", b"")
        if isinstance(body, bytes):
            return body.decode("utf-8", errors="replace")
        return str(body or "")
    if isinstance(html, bytes):
        return html.decode("utf-8", errors="replace")
    return str(html)
