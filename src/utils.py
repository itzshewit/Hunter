"""Utilities: URL canonicalization, HTML text extraction, async pacing."""

import asyncio
import json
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


def extract_jsonld(html: str) -> list[dict]:
    """Extract schema.org JSON-LD objects from a page.

    Universities and scholarship/job boards embed structured data
    (Scholarship, JobPosting, Article, Event...) that RSS/HTML scraping
    misses entirely. Returns a flat list of dicts.
    """
    import json as _json

    soup = BeautifulSoup(html or "", "html.parser")
    items: list[dict] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text() or ""
        raw = raw.strip()
        if not raw:
            continue
        try:
            data = _json.loads(raw)
        except _json.JSONDecodeError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                graph = node.get("@graph")
                if isinstance(graph, list):
                    stack.extend(graph)
                else:
                    items.append(node)
    return items


def jsonld_to_text(items: list[dict], max_chars: int = 2500) -> str:
    """Render JSON-LD items as compact text for LLM context."""
    interesting_types = (
        "scholarship", "jobposting", "job", "article", "event",
        "monetaryamount", "offer", "educational", "course",
    )
    lines = []
    for it in items:
        blob = json.dumps(it, ensure_ascii=False)
        low = blob.lower()
        if not any(t in low for t in interesting_types):
            continue
        lines.append(blob[:800])
        if sum(len(l) for l in lines) > max_chars:
            break
    return "\n".join(lines)[:max_chars]


async def fetch_page_context(url: str, client: httpx.AsyncClient | None = None,
                             max_chars: int = 7000) -> str:
    """Fetch a page and return cleaned text PLUS any schema.org JSON-LD
    structured data (Scholarship/JobPosting blocks) appended as context."""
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
        html = resp.text
        text = html_to_text(html, max_chars=max_chars)
        ld = jsonld_to_text(extract_jsonld(html))
        if ld:
            text = (text + "\n\n[Structured data found on page]:\n" + ld)[:max_chars * 2]
        return text
    except Exception:
        return ""
    finally:
        if owns_client:
            await client.aclose()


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
