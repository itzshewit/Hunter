"""Persistent deduplication & archive storage (JSON + CSV)."""

import csv
import hashlib
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import ARCHIVE_CSV, DISLIKE_SUPPRESS_DAYS, FEEDBACK_JSON, SEEN_JSON
from .models import EvaluatedOpportunity, RawOpportunity
from .utils import canonicalize_url

CSV_FIELDS = [
    "title", "organization", "category", "match_score", "funding_or_pay",
    "deadline", "degree_level", "academic_cycle", "mobility_track",
    "location", "summary",
    "eligibility_summary", "what_they_re_looking_for",
    "key_requirements", "tailored_pitch_draft", "discovery_mechanism",
    "direct_url", "found_at",
]


class Storage:
    """Thread-safe store of seen opportunity URLs and an append-only CSV archive."""

    def __init__(self, seen_path: Path = SEEN_JSON, csv_path: Path = ARCHIVE_CSV,
                 feedback_path: Path = FEEDBACK_JSON):
        self.seen_path = seen_path
        self.csv_path = csv_path
        self.feedback_path = feedback_path
        self._lock = threading.Lock()
        self._seen: dict[str, dict] = {}
        self._feedback: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        self.seen_path.parent.mkdir(parents=True, exist_ok=True)
        if self.seen_path.exists():
            try:
                data = json.loads(self.seen_path.read_text(encoding="utf-8"))
                self._seen = data.get("items", {})
            except (json.JSONDecodeError, OSError):
                self._seen = {}
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_csv_schema()
        self._load_feedback()

    def _load_feedback(self) -> None:
        if self.feedback_path.exists():
            try:
                data = json.loads(self.feedback_path.read_text(encoding="utf-8"))
                self._feedback = data.get("votes", {})
            except (json.JSONDecodeError, OSError):
                self._feedback = {}

    def _save_feedback(self) -> None:
        tmp = self.feedback_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"votes": self._feedback}, indent=2),
                       encoding="utf-8")
        tmp.replace(self.feedback_path)

    def _ensure_csv_schema(self) -> None:
        """Create or migrate the archive CSV to the current column schema."""
        if not self.csv_path.exists() or self.csv_path.stat().st_size == 0:
            with self.csv_path.open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(CSV_FIELDS)
            return
        with self.csv_path.open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames == CSV_FIELDS:
                return
            rows = list(reader)
        with self.csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
            writer.writeheader()
            for row in rows:
                writer.writerow({k: row.get(k, "") for k in CSV_FIELDS})

    def load_matches(self) -> list[EvaluatedOpportunity]:
        """Read all archived matches back as EvaluatedOpportunity objects."""
        opps: list[EvaluatedOpportunity] = []
        if not self.csv_path.exists():
            return opps
        try:
            with self.csv_path.open(newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    try:
                        opps.append(EvaluatedOpportunity(
                            is_relevant=True,
                            category=row.get("category") or "Irrelevant",
                            title=row.get("title", ""),
                            organization=row.get("organization", ""),
                            funding_or_pay=row.get("funding_or_pay", ""),
                            deadline=row.get("deadline", ""),
                            degree_level=row.get("degree_level", ""),
                            academic_cycle=row.get("academic_cycle", ""),
                            mobility_track=row.get("mobility_track", ""),
                            location=row.get("location", ""),
                            summary=row.get("summary", ""),
                            eligibility_summary=row.get("eligibility_summary", ""),
                            what_they_re_looking_for=row.get("what_they_re_looking_for", ""),
                            match_score=int(row.get("match_score") or 0),
                            key_requirements=[
                                r for r in (row.get("key_requirements") or "").split(" || ") if r
                            ],
                            tailored_pitch_draft=row.get("tailored_pitch_draft", ""),
                            discovery_mechanism=row.get("discovery_mechanism", ""),
                            direct_url=row.get("direct_url", ""),
                        ))
                    except Exception:
                        continue
        except OSError:
            pass
        return opps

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
                writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
                writer.writerow({
                    "title": opp.title,
                    "organization": opp.organization,
                    "category": opp.category,
                    "match_score": opp.match_score,
                    "funding_or_pay": opp.funding_or_pay,
                    "deadline": opp.deadline,
                    "degree_level": opp.degree_level,
                    "academic_cycle": opp.academic_cycle,
                    "mobility_track": opp.mobility_track,
                    "location": opp.location,
                    "summary": opp.summary,
                    "eligibility_summary": opp.eligibility_summary,
                    "what_they_re_looking_for": opp.what_they_re_looking_for,
                    "key_requirements": " || ".join(opp.key_requirements or []),
                    "tailored_pitch_draft": opp.tailored_pitch_draft,
                    "discovery_mechanism": opp.discovery_mechanism,
                    "direct_url": opp.direct_url,
                    "found_at": datetime.now(timezone.utc).isoformat(),
                })

    # ---------- user feedback (like / dislike) ----------
    @staticmethod
    def feedback_key(url: str) -> str:
        """Short stable key for a canonical URL, used in callback_data."""
        return hashlib.sha1(canonicalize_url(url).encode()).hexdigest()[:12]

    def record_feedback(self, url: str, vote: str, title: str = "") -> None:
        """vote: 'like' or 'dislike'. Latest vote wins."""
        key = self.feedback_key(url)
        with self._lock:
            self._feedback[key] = {
                "url": canonicalize_url(url),
                "vote": vote,
                "title": title,
                "ts": datetime.now(timezone.utc).isoformat(),
            }
            self._save_feedback()

    def feedback_for(self, url: str) -> dict | None:
        return self._feedback.get(self.feedback_key(url))

    def is_disliked(self, url: str) -> bool:
        """True if the user disliked this URL within the suppression window."""
        fb = self.feedback_for(url)
        if not fb or fb.get("vote") != "dislike":
            return False
        try:
            ts = datetime.fromisoformat(fb["ts"])
        except (KeyError, ValueError):
            return False
        return datetime.now(timezone.utc) - ts < timedelta(days=DISLIKE_SUPPRESS_DAYS)

    def is_liked(self, url: str) -> bool:
        fb = self.feedback_for(url)
        return bool(fb and fb.get("vote") == "like")

    def filter_new(self, items: list[RawOpportunity]) -> tuple[list[RawOpportunity], int]:
        """Return (unseen items, count of duplicates skipped)."""
        new_items, dupes = [], 0
        for item in items:
            if self.is_seen(item.url):
                dupes += 1
            else:
                new_items.append(item)
        return new_items, dupes
