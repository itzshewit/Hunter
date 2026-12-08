"""Seed fetcher — injects a curated registry of known-genuine opportunities.

Aggregators miss institution-specific awards; this guarantees high-value
targets (Berea, NCC, DAAD, need-blind universities, fellowships…) are
evaluated on every run regardless of what feeds return. Edit
data/seed_opportunities.json to add programs.
"""

import json
import logging
from pathlib import Path

from ..config import BASE_DIR
from ..models import RawOpportunity
from .base import BaseFetcher

logger = logging.getLogger(__name__)

SEED_FILE = BASE_DIR / "data" / "seed_opportunities.json"


class SeedFetcher(BaseFetcher):
    name = "seeds"

    def __init__(self, path: Path | None = None):
        super().__init__()
        self.path = path or SEED_FILE

    async def fetch(self) -> list[RawOpportunity]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("[%s] cannot read %s: %s", self.name, self.path, exc)
            return []
        out = []
        for entry in data:
            try:
                out.append(RawOpportunity(
                    title=entry.get("title", ""),
                    organization=entry.get("organization", ""),
                    url=entry.get("url", ""),
                    source="seed",
                    description=entry.get("description", ""),
                    category_hint=entry.get("hint", "scholarship"),
                ))
            except Exception:
                continue
        logger.info("[%s] loaded %d seed opportunities", self.name, len(out))
        return out
