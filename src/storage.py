"""Persistent deduplication & archive storage (JSON + CSV)."""

import csv
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from .config import ARCHIVE_CSV, SEEN_JSON
from .models import RawOpportunity
from .utils import canonicalize_url


class Storage:
    """Thread-safe store of seen opportunity URLs and an append-only CSV archive."""

    def __init__(self, seen_path: Path = SEEN_JSON, csv_path: Path = ARCHIVE_CSV):
        self.seen_path = seen_path
        self.csv_path = csv_path
        self._lock = threading.Lock()
        self._seen: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        self.seen_path.parent.mkdir(parents=True, exist_ok=True)
        if self.seen_path.exists():
            try:
                data = json.loads(self.seen_path.read_text(encoding="utf-8"))
                self._seen = data.get("items", {})
            except (json.JSONDecodeError, OSError):
                self._seen = {}
        if not self.csv_path.exists():
            self.csv_path.parent.mkdir(parents=True, exist_ok=True)
            with self.csv_path.open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(
                    ["title", "organization", "category", "match_score",
                     "funding_or_pay", "deadline", "direct_url", "found_at"]
                )

    def _save(self) -> None:
        tmp = self.seen_path.with_suffix(".json.tmp")
        payload = {"version": 1, "items": self._seen}
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.seen_path)

    def is_seen(self, url: str) -> bool:
        return canonicalize_url(url) in self._seen

    def mark_seen(self, url: str, meta: dict | None = None) -> None:
        canon = canonicalize_url(url)
        if not canon:
            return
        with self._lock:
            if canon not in self._seen:
                self._seen[canon] = {
                    "first_seen": datetime.now(timezone.utc).isoformat(),
                    **(meta or {}),
                }
                self._save()

    def record_match(self, opp) -> None:
        """Append an accepted EvaluatedOpportunity to the CSV archive."""
        with self._lock:
            exists = False
            if self.csv_path.exists():
                with self.csv_path.open(newline="", encoding="utf-8") as f:
                    reader = csv.DictReader(f)
                    canon = canonicalize_url(opp.direct_url)
                    exists = any(
                        canonicalize_url(r.get("direct_url", "")) == canon
                        for r in reader
                    )
            if exists:
                return
            with self.csv_path.open("a", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow([
                    opp.title,
                    opp.organization,
                    opp.category,
                    opp.match_score,
                    opp.funding_or_pay,
                    opp.deadline,
                    opp.direct_url,
                    datetime.now(timezone.utc).isoformat(),
                ])

    def filter_new(self, items: list[RawOpportunity]) -> tuple[list[RawOpportunity], int]:
        """Return (unseen items, count of duplicates skipped)."""
        new_items, dupes = [], 0
        for item in items:
            if self.is_seen(item.url):
                dupes += 1
            else:
                new_items.append(item)
        return new_items, dupes
