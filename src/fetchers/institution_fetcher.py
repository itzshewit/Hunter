"""Institution fetcher — hunts scholarships/funding on OFFICIAL websites.

Aggregators and search engines miss institution-specific awards (trustee
scholarships, named endowments, need-blind packages). This fetcher starts
from a seed list of official financial-aid/scholarship pages, emits those
pages themselves, then follows same-domain links whose text/href look
scholarship-related — going straight to the primary source.
"""

import logging
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from ..config import (
    ENABLE_PLAYWRIGHT,
    INSTITUTION_LINK_RE,
    INSTITUTION_SEED_URLS,
)
from ..models import RawOpportunity
from ..utils import canonicalize_url, html_to_text
from .base import BaseFetcher

logger = logging.getLogger(__name__)

_MAX_LINKS_PER_PAGE = 15
_MAX_ITEMS = 80


class InstitutionFetcher(BaseFetcher):
    name = "institutions"

    def __init__(self, seeds: list[str] | None = None):
        super().__init__()
        self.seeds = seeds if seeds is not None else INSTITUTION_SEED_URLS

    async def fetch(self) -> list[RawOpportunity]:
        results: list[RawOpportunity] = []
        seen: set[str] = set()
        for seed in self.seeds:
            if len(results) >= _MAX_ITEMS:
                break
            try:
                items = await self._crawl(seed, seen)
                results.extend(items)
                logger.info("[%s] %s -> %d items", self.name, seed, len(items))
            except Exception as exc:
                logger.warning("[%s] seed %s failed: %s", self.name, seed, exc)
        return results[:_MAX_ITEMS]

    async def _crawl(self, seed: str, seen: set[str]) -> list[RawOpportunity]:
        resp = await self._get(seed)
        html = resp.text if resp is not None else ""
        if not html and ENABLE_PLAYWRIGHT:
            from .web_scraper import WebScraper
            html = await WebScraper._playwright_html(seed) or ""
        if not html:
            return []
        soup = BeautifulSoup(html, "html.parser")
        out: list[RawOpportunity] = []
        seed_domain = urlparse(seed).netloc

        # 1) The seed page itself is a scholarship listing — emit it
        title = (soup.title.string if soup.title and soup.title.string
                 else seed_domain)
        title = re.sub(r"\s*[|\-–—].*$", "", title).strip() or seed_domain
        canon = canonicalize_url(seed)
        if canon not in seen:
            seen.add(canon)
            out.append(RawOpportunity(
                title=title[:300],
                organization=_org_from_domain(seed_domain),
                url=canon,
                source=f"institution:{seed_domain}",
                description=html_to_text(str(soup))[:3000],
                category_hint="scholarship",
            ))

        # 2) Follow scholarship-looking links on the same domain
        count = 0
        for a in soup.find_all("a", href=True):
            if count >= _MAX_LINKS_PER_PAGE:
                break
            href = urljoin(seed, a["href"])
            parsed = urlparse(href)
            if parsed.scheme not in ("http", "https"):
                continue
            if parsed.netloc != seed_domain:
                continue  # stay on the official domain
            text = a.get_text(" ", strip=True)
            blob = (href + " " + text).lower()
            if not any(k in blob for k in INSTITUTION_LINK_RE):
                continue
            canon = canonicalize_url(href)
            if not canon or canon in seen or canon == canonicalize_url(seed):
                continue
            seen.add(canon)
            count += 1
            snippet = ""
            parent = a.find_parent(["li", "div", "article"])
            if parent:
                snippet = parent.get_text(" ", strip=True)[:1200]
            out.append(RawOpportunity(
                title=(text or parsed.path.rsplit("/", 1)[-1] or "Scholarship")[:300],
                organization=_org_from_domain(seed_domain),
                url=canon,
                source=f"institution:{seed_domain}",
                description=html_to_text(snippet or text)[:2500],
                category_hint="scholarship",
            ))
        return out


def _org_from_domain(domain: str) -> str:
    name = domain.replace("www.", "").split(".")[0]
    return name.replace("-", " ").title()
