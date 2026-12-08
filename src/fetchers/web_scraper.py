"""Scholarship & fellowship portal scraper (httpx + BeautifulSoup, optional Playwright)."""

import logging
import re

from bs4 import BeautifulSoup

from ..config import ENABLE_PLAYWRIGHT, PORTAL_URLS
from ..models import RawOpportunity
from ..utils import canonicalize_url, extract_jsonld, html_to_text
from .base import BaseFetcher

logger = logging.getLogger(__name__)

_SKIP_HOSTS = (
    "facebook.com", "twitter.com", "x.com", "instagram.com", "linkedin.com",
    "youtube.com", "mailto:", "javascript:", "#",
)


class WebScraper(BaseFetcher):
    name = "web"

    def __init__(self, urls: list[str] | None = None):
        super().__init__()
        self.urls = urls if urls is not None else PORTAL_URLS

    async def fetch(self) -> list[RawOpportunity]:
        results: list[RawOpportunity] = []
        for url in self.urls:
            try:
                results.extend(await self._scrape_portal(url))
            except Exception as exc:
                logger.warning("[%s] portal %s error: %s", self.name, url, exc)
        return results

    async def _scrape_portal(self, url: str) -> list[RawOpportunity]:
        resp = await self._get(url)
        if resp is None:
            return []
        html = resp.text

        # JS-shell detection: near-empty body -> optional Playwright fallback
        soup = BeautifulSoup(html, "html.parser")
        if len(soup.get_text(strip=True)) < 200 and ENABLE_PLAYWRIGHT:
            html = await self._playwright_html(url) or html
            soup = BeautifulSoup(html, "html.parser")

        items = self.parse_links(soup, base_url=url, source=f"web:{url}")
        items += self._jsonld_items(html, base_url=url, source=f"web:{url}")
        return items

    @staticmethod
    def _jsonld_items(html: str, base_url: str, source: str) -> list[RawOpportunity]:
        """Emit opportunities from schema.org JSON-LD blocks (Scholarship,
        JobPosting, etc.) — structured data that link-scraping misses."""
        import json as _json
        from urllib.parse import urljoin

        out: list[RawOpportunity] = []
        for node in extract_jsonld(html):
            ntype = str(node.get("@type", "")).lower()
            if not any(k in ntype for k in ("scholarship", "jobposting", "job")):
                continue
            name = node.get("name") or node.get("title") or ""
            link = node.get("url") or ""
            if isinstance(link, list):
                link = link[0] if link else ""
            if not link:
                link = node.get("mainEntityOfPage") or ""
            if isinstance(link, dict):
                link = link.get("@id", "")
            if not name or not link:
                continue
            desc = _json.dumps(node, ensure_ascii=False)[:3000]
            out.append(RawOpportunity(
                title=str(name)[:300],
                organization=str(node.get("provider", {}).get("name", "")
                                 if isinstance(node.get("provider"), dict)
                                 else node.get("hiringOrganization", "") or ""),
                url=canonicalize_url(urljoin(base_url, str(link))),
                source=source + ":jsonld",
                description=html_to_text(desc)[:2500],
                category_hint=ntype,
            ))
        return out

    @staticmethod
    async def _playwright_html(url: str) -> str | None:
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return None
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.goto(url, timeout=30000, wait_until="domcontentloaded")
                content = await page.content()
                await browser.close()
                return content
        except Exception as exc:
            logger.warning("playwright fallback failed for %s: %s", url, exc)
            return None

    @staticmethod
    def parse_links(soup: BeautifulSoup, base_url: str, source: str) -> list[RawOpportunity]:
        """Extract candidate listing links from a portal page."""
        from urllib.parse import urljoin

        out: list[RawOpportunity] = []
        seen: set[str] = set()
        for a in soup.find_all("a", href=True):
            href = urljoin(base_url, a["href"])
            low = href.lower()
            if any(skip in low for skip in _SKIP_HOSTS):
                continue
            canon = canonicalize_url(href)
            if not canon or canon in seen:
                continue
            seen.add(canon)

            text = a.get_text(" ", strip=True)
            # Prefer links that look like listings
            if not text or len(text) < 8:
                continue
            parent = a.find_parent(["article", "li", "div", "h2", "h3"])
            snippet = ""
            if parent:
                snippet = parent.get_text(" ", strip=True)[:1500]
            out.append(RawOpportunity(
                title=text[:300],
                organization=_guess_org_from_url(href),
                url=canon,
                source=source,
                description=html_to_text(snippet)[:2500],
            ))
        return out


def _guess_org_from_url(url: str) -> str:
    from urllib.parse import urlparse
    host = urlparse(url).netloc.replace("www.", "")
    return host.split(".")[0].title() if host else ""
