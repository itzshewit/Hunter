"""Dynamic GitHub discovery fetcher.

Queries GitHub's repository search API for community-maintained
scholarship/internship/fellowship lists, then parses their READMEs.
Unlike the static GITHUB_RAW_REPOS list, this discovers newly published
lists automatically — catching opportunities curated sources miss.
"""

import logging

from ..config import GITHUB_SEARCH_QUERIES
from ..models import RawOpportunity
from ..utils import AsyncRateLimiter
from .base import BaseFetcher
from .github_fetcher import GithubFetcher

logger = logging.getLogger(__name__)

SEARCH_URL = "https://api.github.com/search/repositories"
PER_QUERY = 3          # top-N repos per query
MAX_REPOS = 20         # hard cap per run


class GithubSearchFetcher(BaseFetcher):
    name = "github-search"

    def __init__(self, queries: list[str] | None = None):
        super().__init__()
        self.queries = queries if queries is not None else GITHUB_SEARCH_QUERIES
        self.limiter = AsyncRateLimiter(6.5)  # search API: 10 req/min unauth
        self._seen_repos: set[str] = set()

    async def fetch(self) -> list[RawOpportunity]:
        results: list[RawOpportunity] = []
        repos: list[dict] = []
        for q in self.queries:
            if len(repos) >= MAX_REPOS:
                break
            try:
                found = await self._search(q)
                repos.extend(found[:PER_QUERY])
            except Exception as exc:
                logger.warning("[%s] query %r failed: %s", self.name, q, exc)
        for repo in repos[:MAX_REPOS]:
            try:
                results.extend(await self._fetch_readme(repo))
            except Exception as exc:
                logger.warning("[%s] repo %s failed: %s",
                               self.name, repo.get("full_name"), exc)
        return results

    async def _search(self, query: str) -> list[dict]:
        await self.limiter.wait()
        resp = await self._client.get(SEARCH_URL, params={
            "q": f"{query} in:name,description,readme",
            "sort": "updated",
            "order": "desc",
            "per_page": str(PER_QUERY * 2),
        })
        resp.raise_for_status()
        data = resp.json()
        out = []
        for item in data.get("items", []):
            full = item.get("full_name", "")
            if full and full not in self._seen_repos:
                self._seen_repos.add(full)
                out.append(item)
        return out

    async def _fetch_readme(self, repo: dict) -> list:
        full = repo["full_name"]
        branch = repo.get("default_branch", "main")
        for name in ("README.md", "readme.md"):
            url = f"https://raw.githubusercontent.com/{full}/{branch}/{name}"
            resp = await self._client.get(url)
            if resp.status_code == 200:
                parsed = GithubFetcher.parse_markdown_tables(
                    resp.text, source=f"github-search:{full}")
                # Also catch bullet/numbered lists of opportunities
                parsed += GithubFetcher.parse_markdown_lists(
                    resp.text, source=f"github-search:{full}")
                return parsed
        return []
