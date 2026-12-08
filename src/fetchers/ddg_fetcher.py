"""DuckDuckGo HTML fetcher — executes the discovery-matrix queries.

No API key required: queries html.duckduckgo.com and parses organic
results, so `site:` dorks and exact-phrase formulas work for real.
"""

import asyncio
import logging
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from ..config import ENABLE_PLAYWRIGHT
from ..models import RawOpportunity
from .base import BaseFetcher

logger = logging.getLogger(__name__)

DDG_HTML_URL = "https://html.duckduckgo.com/html/"
MAX_RESULTS_PER_QUERY = 6
QUERY_DELAY_SECONDS = 1.2


def _decode_ddg_url(href: str) -> str:
    """DDG wraps results in /l/?uddg=<encoded>; unwrap to the real URL."""
    href = (href or "").strip()
    if "uddg=" in href:
        parsed = urlparse("https://duckduckgo.com" + href if href.startswith("/") else href)
        qs = parse_qs(parsed.query)
        if qs.get("uddg"):
            return qs["uddg"][0]
    if href.startswith("//"):
        return "https:" + href
    return href


def parse_ddg_results(html_text: str, mechanism: str = "") -> list[RawOpportunity]:
    """Parse a DDG HTML results page into RawOpportunity items."""
    soup = BeautifulSoup(html_text, "html.parser")
    items: list[RawOpportunity] = []
    for a in soup.select("a.result__a")[:MAX_RESULTS_PER_QUERY]:
        title = a.get_text(" ", strip=True)
        url = _decode_ddg_url(a.get("href", ""))
        if not title or not url.startswith("http"):
            continue
        container = a.find_parent("div", class_="result") or a.parent
        snippet_el = container.select_one(".result__snippet") if container else None
        snippet = snippet_el.get_text(" ", strip=True) if snippet_el else ""
        items.append(RawOpportunity(
            title=title,
            url=url,
            source="duckduckgo",
            description=snippet,
            mechanism=mechanism,
            category_hint="",
        ))
    return items


class DdgFetcher(BaseFetcher):
    """Runs the rotated discovery queries against DuckDuckGo HTML."""

    name = "ddg"

    def __init__(self, queries: list[dict] | None = None):
        super().__init__()
        self.queries = queries or []

    async def fetch(self) -> list[RawOpportunity]:
        from ..utils import canonicalize_url
        items: list[RawOpportunity] = []
        pending: list[dict] = []
        for entry in self.queries:
            mechanism = entry.get("mechanism", "")
            query = entry.get("query", "")
            if not query:
                continue
            try:
                resp = await self._client.get(
                    DDG_HTML_URL, params={"q": query},
                )
                if resp.status_code == 200 and "result__a" in resp.text:
                    found = parse_ddg_results(resp.text, mechanism)
                    logger.info("[%s] '%s' -> %d results", self.name,
                                query[:70], len(found))
                    items.extend(found)
                else:
                    logger.info("[%s] '%s' -> HTTP %s (queued for browser)",
                                self.name, query[:60], resp.status_code)
                    pending.append(entry)
            except Exception as exc:
                logger.warning("[%s] query failed '%s': %s", self.name, query[:60], exc)
                pending.append(entry)
            await asyncio.sleep(QUERY_DELAY_SECONDS)

        # DDG serves a 202 anomaly challenge to plain HTTP — retry pending
        # queries through a real browser when Playwright is available.
        if pending and ENABLE_PLAYWRIGHT:
            items.extend(await self._browser_queries(pending))

        seen, unique = set(), []
        for it in items:
            canon = canonicalize_url(it.url)
            if canon and canon not in seen:
                seen.add(canon)
                unique.append(it)
        return unique

    @staticmethod
    async def _browser_queries(pending: list[dict]) -> list[RawOpportunity]:
        """Run queries through headless Chromium to pass DDG's bot check."""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return []
        items: list[RawOpportunity] = []
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                page = await browser.new_page()
                for entry in pending:
                    query = entry.get("query", "")
                    mechanism = entry.get("mechanism", "")
                    try:
                        from urllib.parse import urlencode
                        url = f"{DDG_HTML_URL}?{urlencode({'q': query})}"
                        await page.goto(url, timeout=30000,
                                        wait_until="domcontentloaded")
                        await page.wait_for_timeout(2000)
                        html = await page.content()
                        found = parse_ddg_results(html, mechanism)
                        logger.info("[%s] browser '%s' -> %d results",
                                    DdgFetcher.name, query[:60], len(found))
                        items.extend(found)
                    except Exception as exc:
                        logger.warning("[%s] browser query failed '%s': %s",
                                       DdgFetcher.name, query[:60], exc)
                    await asyncio.sleep(QUERY_DELAY_SECONDS)
                await browser.close()
        except Exception as exc:
            logger.warning("[%s] playwright pass failed: %s", DdgFetcher.name, exc)
        return items
