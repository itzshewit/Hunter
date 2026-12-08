"""Utilities: URL canonicalization, HTML text extraction, async pacing."""

import asyncio
import re
import time
from html import unescape
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

from .config import HTTP_TIMEOUT_SECONDS, USER_AGENT

# Query params that are tracking/utm noise and must be stripped
_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAM_NAMES = {
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid",
    "igshid", "ref", "ref_src", "spm", "yclid", "vero_id",
}

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t]+")


def canonicalize_url(url: str) -> str:
    """Normalize a URL for deduplication.

    - lowercase scheme/host, strip default ports
    - strip fragment
    - drop tracking query params, sort remaining params
    - strip trailing slash on path (except root)
    """
    url = (url or "").strip()
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url

    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    # strip default port
    if ":" in netloc:
        host, _, port = netloc.rpartition(":")
        if port in {"80", "443"} or (scheme == "http" and port == "80") or (
            scheme == "https" and port == "443"
        ):
            netloc = host

    path = parts.path or "/"
    if path != "/":
        path = path.rstrip("/") or "/"

    kept = []
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        kl = k.lower()
        if kl.startswith(_TRACKING_PARAM_PREFIXES) or kl in _TRACKING_PARAM_NAMES:
            continue
        kept.append((k, v))
    kept.sort()
    query = urlencode(kept)

    return urlunsplit((scheme, netloc, path, query, ""))


def html_to_text(html: str, max_chars: int | None = None) -> str:
    """Extract readable text from HTML, dropping nav/footer/script/style noise."""
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav", "aside"]):
        tag.decompose()
    text = soup.get_text("\n")
    lines = [_WS_RE.sub(" ", unescape(line)).strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    out = "\n".join(lines)
    if max_chars and len(out) > max_chars:
        out = out[:max_chars]
    return out


async def fetch_text(url: str, client: httpx.AsyncClient | None = None,
                     max_chars: int | None = None) -> str:
    """Fetch a URL and return cleaned text. Returns '' on failure."""
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(HTTP_TIMEOUT_SECONDS),
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        )
    try:
        resp = await client.get(url)
        resp.raise_for_status()
        return html_to_text(resp.text, max_chars=max_chars)
    except Exception:
        return ""
    finally:
        if owns_client:
            await client.aclose()


class AsyncRateLimiter:
    """Simple async pacing limiter: enforces a minimum interval between calls."""

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            delay = self.min_interval - (now - self._last)
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()
