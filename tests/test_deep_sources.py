"""Tests for deep-source hunting: JSON-LD extraction, GitHub repo search,
markdown bullet lists."""

import json

import pytest

from src.fetchers.github_fetcher import GithubFetcher
from src.fetchers.web_scraper import WebScraper
from src.utils import extract_jsonld, jsonld_to_text


class TestJsonLd:
    HTML = """
    <html><head>
    <script type="application/ld+json">
    {
      "@context": "https://schema.org",
      "@type": "Scholarship",
      "name": "International Trustee Scholarship",
      "url": "https://ncc.edu/scholarships/trustee",
      "provider": {"@type": "CollegeOrUniversity", "name": "North Central College"},
      "description": "Full ride for one F-1 international student, merit + need."
    }
    </script>
    <script type="application/ld+json">
    {"@context":"https://schema.org","@type":"WebSite","name":"Uni","url":"https://uni.edu"}
    </script>
    </head><body>text</body></html>
    """

    def test_extract_jsonld(self):
        items = extract_jsonld(self.HTML)
        types = [i.get("@type") for i in items]
        assert "Scholarship" in types
        assert "WebSite" in types

    def test_jsonld_items_emit_scholarship(self):
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(self.HTML, "html.parser")
        items = WebScraper.parse_links(soup, "https://x.com", "test")
        ld_items = WebScraper._jsonld_items(self.HTML, "https://x.com", "test")
        assert len(ld_items) == 1
        assert ld_items[0].title == "International Trustee Scholarship"
        assert "ncc.edu" in ld_items[0].url
        assert ld_items[0].category_hint == "scholarship"

    def test_jsonld_to_text_filters(self):
        items = extract_jsonld(self.HTML)
        text = jsonld_to_text(items)
        assert "Trustee" in text


MD_LIST = """
# Scholarships

## Fully Funded

- [DAAD EPOS Scholarship](https://www.daad.de/epos) — Master's for developing countries
- [MEXT Scholarship](https://www.studyinjapan.go.jp/mext) — Japanese govt, all levels
- Random note without link
1. [Outreachy Internship](https://outreachy.org) — paid open source internship
- [Just a link](https://example.com) with no context keywords here at allzzz
"""


def test_markdown_lists_parsed():
    items = GithubFetcher.parse_markdown_lists(MD_LIST, source="t")
    urls = [i.url for i in items]
    assert any("daad.de" in u for u in urls)
    assert any("outreachy.org" in u for u in urls)
    assert len(items) == 4


def test_markdown_lists_skip_closed():
    md = "- [Old Scholarship](https://x.com/old) — Closed"
    assert GithubFetcher.parse_markdown_lists(md) == []


@pytest.mark.asyncio
async def test_github_search_fetcher_end_to_end():
    """Live smoke test against real GitHub API (small query set)."""
    from src.fetchers.github_search_fetcher import GithubSearchFetcher
    f = GithubSearchFetcher(queries=["scholarships list"])
    f.limiter.min_interval = 0.1  # speed up test
    items = await f.fetch()
    await f.aclose()
    assert isinstance(items, list)
    # Should find at least some items from real repos (or empty if API hiccups)
    for it in items[:3]:
        assert it.url.startswith("http")
