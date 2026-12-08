"""Fetcher for curated GitHub repos that maintain Markdown internship tables."""

import logging
import re
from urllib.parse import urlparse

from ..config import GITHUB_RAW_REPOS
from ..models import RawOpportunity
from ..utils import canonicalize_url, html_to_text
from .base import BaseFetcher

logger = logging.getLogger(__name__)

_TABLE_ROW_RE = re.compile(r"^\s*\|(.+)\|\s*$")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_CLOSED_RE = re.compile(r"🔒|closed|expired|no longer", re.IGNORECASE)


class GithubFetcher(BaseFetcher):
    name = "github"

    def __init__(self, repos: list[str] | None = None):
        super().__init__()
        self.repos = repos if repos is not None else GITHUB_RAW_REPOS

    async def fetch(self) -> list[RawOpportunity]:
        results: list[RawOpportunity] = []
        for raw_url in self.repos:
            try:
                results.extend(await self._fetch_repo(raw_url))
            except Exception as exc:
                logger.warning("[%s] repo %s error: %s", self.name, raw_url, exc)
        return results

    async def _fetch_repo(self, raw_url: str) -> list[RawOpportunity]:
        resp = await self._get(raw_url)
        if resp is None:
            return []
        return self.parse_markdown_tables(resp.text, source=f"github:{raw_url}")

    @staticmethod
    def parse_markdown_tables(markdown: str, source: str = "github") -> list[RawOpportunity]:
        """Parse Markdown pipe tables into RawOpportunity objects."""
        opportunities: list[RawOpportunity] = []
        lines = markdown.splitlines()

        i = 0
        while i < len(lines):
            line = lines[i]
            if not _TABLE_ROW_RE.match(line):
                i += 1
                continue
            # collect contiguous table block
            block: list[str] = []
            while i < len(lines) and _TABLE_ROW_RE.match(lines[i]):
                block.append(lines[i])
                i += 1
            opportunities.extend(
                GithubFetcher._parse_table_block(block, source)
            )

        return opportunities

    _LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.+)$")

    @classmethod
    def parse_markdown_lists(cls, markdown: str,
                             source: str = "github") -> list[RawOpportunity]:
        """Parse bullet/numbered lists where each item contains a link.

        Many community scholarship lists use '- [Name](url) — description'
        instead of tables.
        """
        out: list[RawOpportunity] = []
        lines = markdown.splitlines()
        in_code = False
        for i, line in enumerate(lines):
            if line.strip().startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                continue
            m = cls._LIST_ITEM_RE.match(line)
            if not m:
                continue
            content = m.group(1)
            lm = _MD_LINK_RE.search(content)
            if not lm:
                continue
            url = lm.group(2)
            if not url.startswith("http"):
                continue
            row_text = content + " " + (lines[i + 1].strip() if i + 1 < len(lines) else "")
            if _CLOSED_RE.search(row_text):
                continue
            title = _clean(lm.group(1)) or url
            desc = _clean(content)[:2000]
            out.append(RawOpportunity(
                title=title[:300],
                organization="",
                url=canonicalize_url(url),
                source=source,
                description=html_to_text(desc)[:2500],
                category_hint="list",
            ))
        return out

    @staticmethod
    def _parse_table_block(block: list[str], source: str) -> list[RawOpportunity]:
        # Split cells for a row
        def cells(row: str) -> list[str]:
            inner = row.strip().strip("|")
            return [c.strip() for c in inner.split("|")]

        rows = [cells(r) for r in block if _TABLE_ROW_RE.match(r)]
        if len(rows) < 2:
            return []
        header = [h.lower() for h in rows[0]]
        # separator row like |---|---|
        if all(set(c) <= set("-: ") for c in rows[1]):
            rows = rows[:1] + rows[2:]

        out: list[RawOpportunity] = []
        for row in rows[1:]:
            if not row or all(not c for c in row):
                continue
            row_text = " | ".join(row)
            if _CLOSED_RE.search(row_text):
                continue

            # Find the cell containing a markdown link -> application URL
            url = ""
            link_text = ""
            for cell in row:
                m = _MD_LINK_RE.search(cell)
                if m:
                    link_text = m.group(1)
                    url = m.group(2)
                    break
            if not url:
                # fall back to bare URL in row
                m = re.search(r"https?://[^\s|)]+", row_text)
                if m:
                    url = m.group(0)
            if not url:
                continue

            # Map cells heuristically by header position
            def cell_for(*keywords: str) -> str:
                for idx, h in enumerate(header):
                    if idx < len(row) and any(k in h for k in keywords):
                        return row[idx]
                return ""

            company = cell_for("company", "organization", "employer") or _clean(row[0] if row else "")
            role = cell_for("role", "position", "title", "job") or _clean(row[1] if len(row) > 1 else "")
            location = cell_for("location", "city")
            posted = cell_for("date", "posted")

            title = _clean(link_text) or role or "Tech role"
            if role and company:
                title = f"{role} @ {company}"
            elif role:
                title = role

            desc = f"Location: {location}\nPosted: {posted}\n{row_text[:2000]}"
            out.append(RawOpportunity(
                title=title,
                organization=_clean(company),
                url=canonicalize_url(_resolve_redirect(url)),
                source=source,
                description=html_to_text(desc)[:3000],
                category_hint="internship",
            ))
        return out


def _clean(s: str) -> str:
    s = _MD_LINK_RE.sub(lambda m: m.group(1) or m.group(2), s or "")
    return re.sub(r"[*_`~]", "", s).strip()


def _resolve_redirect(url: str) -> str:
    """Leave redirect shorteners as-is (no extra HTTP call); canonicalization handles dupes."""
    return url
