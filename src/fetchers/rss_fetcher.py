"""RSS/Atom feed + public JSON endpoint fetcher."""

import json
import logging
from urllib.parse import urlparse

import feedparser

from ..config import RSS_FEEDS
from ..models import RawOpportunity
from ..utils import canonicalize_url, html_to_text
from .base import BaseFetcher

logger = logging.getLogger(__name__)


def _is_json_feed(url: str) -> bool:
    return urlparse(url).path.endswith(".json") or "api" in urlparse(url).path


class RssFetcher(BaseFetcher):
    name = "rss"

    def __init__(self, feeds: list[str] | None = None):
        super().__init__()
        self.feeds = feeds if feeds is not None else RSS_FEEDS

    async def fetch(self) -> list[RawOpportunity]:
        results: list[RawOpportunity] = []
        for feed_url in self.feeds:
            try:
                if _is_json_feed(feed_url):
                    results.extend(await self._fetch_json(feed_url))
                else:
                    results.extend(await self._fetch_rss(feed_url))
            except Exception as exc:
                logger.warning("[%s] feed %s error: %s", self.name, feed_url, exc)
        return results

    async def _fetch_rss(self, feed_url: str) -> list[RawOpportunity]:
        resp = await self._get(feed_url)
        if resp is None:
            return []
        parsed = feedparser.parse(resp.text)
        out = []
        for entry in parsed.entries:
            link = entry.get("link", "")
            title = entry.get("title", "").strip()
            if not link or not title:
                continue
            summary = entry.get("summary", "") or entry.get("description", "")
            out.append(RawOpportunity(
                title=title,
                organization=entry.get("author", "") or _guess_org(link),
                url=canonicalize_url(link),
                source=f"rss:{feed_url}",
                description=html_to_text(str(summary))[:4000],
            ))
        return out

    async def _fetch_json(self, url: str) -> list[RawOpportunity]:
        resp = await self._get(url)
        if resp is None:
            return []
        try:
            data = json.loads(resp.text)
        except json.JSONDecodeError:
            # Some feeds serve JSON inside XML-ish wrappers; try feedparser fallback
            return []

        # remoteok.com/api returns an array whose index 0 is metadata
        items = data
        if isinstance(data, dict):
            for key in ("jobs", "data", "results", "items"):
                if isinstance(data.get(key), list):
                    items = data[key]
                    break
            else:
                items = []
        if isinstance(items, list) and items and isinstance(items[0], dict) and (
            "info" in items[0] or "legal" in items[0]
        ):
            items = items[1:]

        out = []
        for job in items:
            if not isinstance(job, dict):
                continue
            link = (
                job.get("url") or job.get("apply_url") or job.get("job_url")
                or job.get("link") or ""
            )
            title = (
                job.get("title") or job.get("position")
                or job.get("jobTitle") or job.get("name") or ""
            )
            if not link or not title:
                continue
            desc_parts = [
                str(job.get("description") or job.get("description_text")
                    or job.get("jobDescription") or job.get("jobExcerpt") or ""),
                str(job.get("tags") or job.get("jobIndustry") or ""),
                str(job.get("category") or job.get("jobType") or ""),
            ]
            out.append(RawOpportunity(
                title=str(title).strip(),
                organization=str(
                    job.get("company") or job.get("company_name")
                    or job.get("companyName") or job.get("organization")
                    or _guess_org(link) or ""
                ),
                url=canonicalize_url(str(link)),
                source=f"json:{url}",
                description=html_to_text(" ".join(desc_parts))[:4000],
                category_hint=str(job.get("category") or ""),
            ))
        return out


def _guess_org(url: str) -> str:
    host = urlparse(url).netloc.replace("www.", "")
    return host.split(".")[0].title() if host else ""
