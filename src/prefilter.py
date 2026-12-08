"""Deterministic zero-token pre-filter applied before any LLM call."""

import re

from .config import DOMAIN_KEYWORDS, HARD_REJECT_KEYWORDS
from .models import RawOpportunity

_WORD_RE_CACHE: dict[str, re.Pattern] = {}


def _kw_match(keyword: str, text: str) -> bool:
    """Substring match for normal keywords; word-boundary for very short ones
    ('ai', 'ml ') to avoid matching inside unrelated words."""
    kw = keyword.strip()
    if len(kw) <= 2:
        pat = _WORD_RE_CACHE.get(kw)
        if pat is None:
            pat = re.compile(r"(?<![a-z])" + re.escape(kw) + r"(?![a-z])")
            _WORD_RE_CACHE[kw] = pat
        return bool(pat.search(text))
    return kw in text


def _haystack(item: RawOpportunity) -> str:
    return " ".join(
        [item.title, item.organization, item.description, item.category_hint]
    ).lower()


def passes_prefilter(item: RawOpportunity) -> tuple[bool, str]:
    """Return (passed, reason). Deterministic keyword gate."""
    text = _haystack(item)

    for kw in HARD_REJECT_KEYWORDS:
        if kw in text:
            return False, f"hard-reject keyword: {kw}"

    # 'ai'/'ml' are short; use word-boundary matching for them
    matched = [kw for kw in DOMAIN_KEYWORDS if _kw_match(kw, text)]
    if not matched:
        return False, "no domain keyword match"

    return True, f"domain keywords: {', '.join(matched[:4])}"


def filter_items(items: list[RawOpportunity]) -> tuple[list[RawOpportunity], int]:
    """Filter a list; returns (passed_items, rejected_count)."""
    passed, rejected = [], 0
    for item in items:
        ok, _ = passes_prefilter(item)
        if ok:
            passed.append(item)
        else:
            rejected += 1
    return passed, rejected
