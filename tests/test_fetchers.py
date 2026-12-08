"""Tests for RSS/JSON parsing and GitHub Markdown table parsing."""

import json

import pytest

from src.fetchers.github_fetcher import GithubFetcher
from src.fetchers.rss_fetcher import RssFetcher


SAMPLE_RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel>
<title>Jobs</title>
<item>
  <title>Python Developer Internship</title>
  <link>https://jobs.example.com/py-intern?utm_source=rss</link>
  <description>&lt;p&gt;Paid remote internship in Python.&lt;/p&gt;</description>
  <author>Acme Corp</author>
</item>
<item>
  <title>No Link Item</title>
</item>
</channel></rss>
"""

REMOTEOK_JSON = json.dumps([
    {"info": "metadata", "legal": "x"},
    {"position": "Backend Engineer", "company": "Acme",
     "url": "https://remoteok.com/l/123", "tags": ["python"]},
    {"position": "Designer", "company": "Beta",
     "url": "https://remoteok.com/l/456"},
])

JOBICY_JSON = json.dumps({
    "jobs": [
        {"jobTitle": "Android Developer", "companyName": "Gamma",
         "url": "https://jobicy.com/jobs/9", "jobDescription": "Kotlin role"},
    ]
})


class _FakeResponse:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class _FakeClient:
    """Minimal stand-in for httpx.AsyncClient._get responses."""
    def __init__(self, mapping):
        self.mapping = mapping

    async def get(self, url):
        for key, val in self.mapping.items():
            if key in url:
                return _FakeResponse(val)
        raise RuntimeError("no route")

    async def aclose(self):
        pass


@pytest.mark.asyncio
async def test_rss_parse():
    fetcher = RssFetcher(feeds=["https://feed.example.com/rss"])
    fetcher._client = _FakeClient({"feed.example.com": SAMPLE_RSS})
    items = await fetcher.fetch()
    assert len(items) == 1
    assert items[0].title == "Python Developer Internship"
    assert "utm_source" not in items[0].url  # canonicalized
    assert items[0].organization == "Acme Corp"
    await fetcher.aclose()


@pytest.mark.asyncio
async def test_remoteok_metadata_skipped():
    fetcher = RssFetcher(feeds=["https://remoteok.com/api"])
    fetcher._client = _FakeClient({"remoteok.com": REMOTEOK_JSON})
    items = await fetcher.fetch()
    titles = [i.title for i in items]
    assert "Backend Engineer" in titles and "Designer" in titles
    assert all(i.title != "metadata" for i in items)
    await fetcher.aclose()


@pytest.mark.asyncio
async def test_jobicy_dict_wrapped():
    fetcher = RssFetcher(feeds=["https://jobicy.com/api/v2/remote-jobs"])
    fetcher._client = _FakeClient({"jobicy.com": JOBICY_JSON})
    items = await fetcher.fetch()
    assert len(items) == 1
    assert items[0].organization == "Gamma"
    await fetcher.aclose()


@pytest.mark.asyncio
async def test_dead_feed_does_not_crash():
    fetcher = RssFetcher(feeds=["https://dead.example.com/feed"])
    fetcher._client = _FakeClient({})
    items = await fetcher.fetch()
    assert items == []
    await fetcher.aclose()


SAMPLE_MD = """# Internships

| Company | Role | Location | Application | Date Posted |
|---------|------|----------|-------------|-------------|
| Acme | [SWE Intern](https://acme.com/apply) | Remote | [Apply](https://simplify.jobs/p/acme) | 2026-01-01 |
| Beta | ML Intern 🔒 | Remote | [Apply](https://beta.com/apply) | 2026-01-02 |
| Gamma | Closed Role | NYC | [Apply](https://gamma.com/apply) | 2025-12-01 |
| Delta | Junior Android Dev | Remote | [Apply](https://delta.com/apply) | 2026-01-03 |
"""


def test_github_markdown_table_parse():
    items = GithubFetcher.parse_markdown_tables(SAMPLE_MD, source="test")
    urls = [i.url for i in items]
    assert len(items) == 2  # closed/locked rows skipped
    assert any("acme" in u or "simplify" in u for u in urls)
    assert any("delta" in u for u in urls)


def test_github_table_no_header_separator():
    md = """| A | B |
|---|---|
| x | [r](https://x.com/a) |
"""
    items = GithubFetcher.parse_markdown_tables(md)
    assert len(items) == 1
