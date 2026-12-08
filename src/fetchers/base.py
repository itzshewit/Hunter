"""Abstract base fetcher with standardized timeouts & error handling."""

import abc
import logging

import httpx

from ..config import HTTP_TIMEOUT_SECONDS, USER_AGENT
from ..models import RawOpportunity

logger = logging.getLogger(__name__)


class BaseFetcher(abc.ABC):
    name: str = "base"

    def __init__(self):
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(HTTP_TIMEOUT_SECONDS),
            headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
            follow_redirects=True,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(self, url: str) -> httpx.Response | None:
        """GET with graceful failure; returns None on any error."""
        try:
            resp = await self._client.get(url)
            resp.raise_for_status()
            return resp
        except Exception as exc:
            logger.warning("[%s] GET %s failed: %s", self.name, url, exc)
            return None

    @abc.abstractmethod
    async def fetch(self) -> list[RawOpportunity]:
        """Fetch and return raw opportunities. Must never raise."""
