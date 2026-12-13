import asyncio
import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup


DEFAULT_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

SPA_MOUNT_RE = re.compile(
    r'<div[^>]+id=["\'](?:root|app|__next|__nuxt)["\']',
    re.IGNORECASE,
)

CARD_LOCATION_RE = re.compile(
    r"\b(Chennai|Bengaluru|Bangalore|Coimbatore|Madurai|Hyderabad|Pune|Mumbai|Delhi|Noida|Gurgaon|Gurugram|Remote|Hybrid)\b",
    re.IGNORECASE,
)

CARD_EXPERIENCE_RE = re.compile(
    r"\b(?:\d+\s*(?:-|–|—|to)\s*\d+\s*years?|\d+\+?\s*years?|freshers?|entry[- ]level)\b",
    re.IGNORECASE,
)


def extract_visible_text(html_text: str) -> str:
    """Return normalized visible text from HTML with script/style/noscript stripped."""
    if not html_text:
        return ""
    soup = BeautifulSoup(html_text, "html.parser")
    for el in soup(["script", "style", "noscript"]):
        el.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()


def needs_spa_fallback(
    html_text: str,
    visible_text: str | None = None,
) -> bool:
    """Return True only when static HTML appears to be an unrendered JS/SPA shell."""
    if not html_text or not html_text.strip():
        return False
    stripped = html_text.lstrip()
    if stripped.startswith("<?xml"):
        return False

    text = visible_text if visible_text is not None else extract_visible_text(html_text)
    if len(text) < 60:
        return True

    if len(text) < 180 and SPA_MOUNT_RE.search(html_text):
        soup = BeautifulSoup(html_text, "html.parser")
        meaningful_links = [
            a for a in soup.find_all("a", href=True)
            if a.get_text(" ", strip=True)
        ]
        if len(meaningful_links) < 3:
            return True

    return False


def _parse_card_metadata(card_text: str) -> dict[str, str | None]:
    lines = [
        re.sub(r"\s+", " ", line).strip()
        for line in (card_text or "").splitlines()
        if line.strip()
    ]
    title = lines[0] if lines else None
    loc_match = CARD_LOCATION_RE.search(card_text or "")
    exp_match = CARD_EXPERIENCE_RE.search(card_text or "")
    return {
        "title": title,
        "location": loc_match.group(1) if loc_match else None,
        "experience": exp_match.group(0) if exp_match else None,
    }


class SpaBrowserSession:
    """Lazy, reusable headless Chromium session for conditional SPA rendering."""

    def __init__(
        self,
        *,
        max_concurrent_pages: int = 2,
        navigation_timeout_ms: int = 25000,
        content_wait_ms: int = 10000,
        post_load_ms: int = 800,
        user_agent: str = DEFAULT_BROWSER_UA,
    ):
        self._semaphore = asyncio.Semaphore(max_concurrent_pages)
        self._navigation_timeout_ms = navigation_timeout_ms
        self._content_wait_ms = content_wait_ms
        self._post_load_ms = post_load_ms
        self._user_agent = user_agent
        self._playwright = None
        self._browser = None
        self._launch_lock = asyncio.Lock()
        self._page_cache: dict[str, dict[str, Any]] = {}
        self.fallbacks_triggered: int = 0
        self.render_errors: list[dict[str, str]] = []

    async def __aenter__(self) -> "SpaBrowserSession":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def _ensure_browser(self):
        if self._browser is not None:
            return self._browser
        async with self._launch_lock:
            if self._browser is None:
                from playwright.async_api import async_playwright

                self._playwright = await async_playwright().start()
                self._browser = await self._playwright.chromium.launch(headless=True)
        return self._browser

    async def close(self) -> None:
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None

    async def render_page(
        self,
        url: str,
        *,
        min_text_len: int = 60,
        expand_card_buttons: bool = False,
        max_cards_to_expand: int = 60,
    ) -> dict[str, Any]:
        """Render a URL in headless Chromium using domcontentloaded + content readiness."""
        if not expand_card_buttons and url in self._page_cache:
            return self._page_cache[url]

        self.fallbacks_triggered += 1
        async with self._semaphore:
            context = None
            page = None
            try:
                browser = await self._ensure_browser()
                context = await browser.new_context(user_agent=self._user_agent)
                page = await context.new_page()

                network_urls: list[str] = []
                page.on(
                    "request",
                    lambda req: network_urls.append(req.url)
                    if req.resource_type in ("xhr", "fetch")
                    else None,
                )

                response = await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=self._navigation_timeout_ms,
                )
                status_code = response.status if response else None

                try:
                    await page.wait_for_function(
                        f"() => document.body && document.body.innerText.trim().length >= {int(min_text_len)}",
                        timeout=self._content_wait_ms,
                    )
                except Exception:
                    pass

                if self._post_load_ms > 0:
                    await page.wait_for_timeout(self._post_load_ms)

                card_links: list[dict[str, Any]] = []
                if expand_card_buttons:
                    card_links = await self._extract_interactive_card_links(
                        page,
                        page.url,
                        max_cards=max_cards_to_expand,
                    )

                html = await page.content()
                final_url = page.url
                visible_text = extract_visible_text(html)

                res = {
                    "ok": True,
                    "status_code": status_code,
                    "final_url": final_url,
                    "html": html,
                    "visible_text": visible_text,
                    "card_links": card_links,
                    "network_urls": list(dict.fromkeys(network_urls)),
                    "error": None,
                }
                if not expand_card_buttons:
                    self._page_cache[url] = res
                return res
            except Exception as exc:
                err = f"{type(exc).__name__}: {exc}"
                self.render_errors.append({"url": url, "error": err})
                return {
                    "ok": False,
                    "status_code": None,
                    "final_url": None,
                    "html": "",
                    "visible_text": "",
                    "card_links": [],
                    "network_urls": [],
                    "error": err,
                }
            finally:
                if page is not None:
                    try:
                        await page.close()
                    except Exception:
                        pass
                if context is not None:
                    try:
                        await context.close()
                    except Exception:
                        pass

    async def _extract_interactive_card_links(
        self,
        page,
        base_url: str,
        *,
        max_cards: int = 60,
    ) -> list[dict[str, Any]]:
        """Expand SPA job-card buttons (when listings are buttons) to capture revealed detail URLs."""
        from urllib.parse import urlparse

        discovered: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        base_host = (urlparse(base_url).hostname or "").lower()

        # Dismiss cookie banners if present so they don't intercept clicks or pollute links
        for selector in (
            "button.cky-btn-reject",
            "button.cky-btn-accept",
            "button:has-text('Reject All')",
            "button:has-text('Accept All')",
        ):
            try:
                banner_btn = page.locator(selector).first
                if await banner_btn.count() and await banner_btn.is_visible():
                    await banner_btn.click(timeout=1000)
                    await page.wait_for_timeout(200)
                    break
            except Exception:
                pass

        initial_hrefs = set(
            await page.eval_on_selector_all(
                "a[href]",
                "els => els.map(e => e.href)",
            )
        )

        button_handles = await page.locator("button").element_handles()

        for btn in button_handles[:max_cards]:
            try:
                raw_text = (await btn.inner_text()).strip()
            except Exception:
                continue

            if not raw_text or len(raw_text) < 20:
                continue
            lower = raw_text.lower()
            if any(skip in lower for skip in ("cookie", "accept", "reject", "open menu", "close", "filter", "consent")):
                continue
            if not (CARD_EXPERIENCE_RE.search(raw_text) or CARD_LOCATION_RE.search(raw_text)):
                continue

            before_hrefs = set(
                await page.eval_on_selector_all(
                    "a[href]",
                    "els => els.map(e => e.href)",
                )
            )
            try:
                await btn.scroll_into_view_if_needed(timeout=1500)
                await btn.click(timeout=2000)
                await page.wait_for_timeout(150)
            except Exception:
                continue

            after_hrefs = await page.eval_on_selector_all(
                "a[href]",
                "els => els.map(e => ({text: (e.innerText || '').trim(), href: e.href}))",
            )
            new_links = [
                item for item in after_hrefs
                if item.get("href")
                and (item["href"] not in before_hrefs or item["href"] not in initial_hrefs)
            ]

            meta = _parse_card_metadata(raw_text)
            for item in new_links:
                abs_url = urljoin(base_url, item["href"])
                parsed_item = urlparse(abs_url)
                item_host = (parsed_item.hostname or "").lower()
                if item_host and base_host and item_host != base_host and not any(
                    k in abs_url.lower() for k in ("greenhouse", "lever", "workday", "zoho", "keka", "darwinbox", "ashby", "smartrecruiters", "workable")
                ):
                    continue
                if "cookie" in abs_url.lower() or abs_url.rstrip("/") == base_url.rstrip("/"):
                    continue
                discovered.append({
                    "text": meta["title"] or item.get("text") or raw_text[:120],
                    "url": abs_url,
                    "location": meta["location"],
                    "experience": meta["experience"],
                })

        return discovered


async def render_spa_page(
    url: str,
    *,
    browser_session: SpaBrowserSession | None = None,
    min_text_len: int = 60,
    expand_card_buttons: bool = False,
) -> dict[str, Any]:
    """Render a URL reusing a shared SpaBrowserSession when supplied."""
    if browser_session is not None:
        return await browser_session.render_page(
            url,
            min_text_len=min_text_len,
            expand_card_buttons=expand_card_buttons,
        )
    async with SpaBrowserSession() as temp_session:
        return await temp_session.render_page(
            url,
            min_text_len=min_text_len,
            expand_card_buttons=expand_card_buttons,
        )
