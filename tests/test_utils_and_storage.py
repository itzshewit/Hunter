"""Tests for URL canonicalization, HTML extraction, and storage dedup."""

import csv
import json
from pathlib import Path

import pytest

from src.models import RawOpportunity
from src.storage import Storage
from src.utils import canonicalize_url, html_to_text


class TestCanonicalizeUrl:
    @pytest.mark.parametrize("raw,expected", [
        ("HTTPS://Example.COM/path/?utm_source=x&id=2", "https://example.com/path?id=2"),
        ("https://example.com/path/", "https://example.com/path"),
        ("https://example.com/", "https://example.com/"),
        ("https://example.com/a?b=1&a=2&utm_medium=e", "https://example.com/a?a=2&b=1"),
        ("https://example.com/p#section", "https://example.com/p"),
        ("https://example.com:443/x", "https://example.com/x"),
        ("", ""),
    ])
    def test_cases(self, raw, expected):
        assert canonicalize_url(raw) == expected

    def test_tracking_params_stripped(self):
        url = "https://site.com/job?utm_campaign=abc&gclid=xyz&keep=1"
        assert canonicalize_url(url) == "https://site.com/job?keep=1"

    def test_equivalent_urls_dedupe(self):
        a = canonicalize_url("https://x.com/job/1?utm_source=news")
        b = canonicalize_url("https://x.com/job/1/")
        assert a == b


class TestHtmlToText:
    def test_strips_tags_and_scripts(self):
        html = "<html><script>bad()</script><body><p>Hello <b>World</b></p></body></html>"
        text = html_to_text(html)
        assert "Hello" in text and "World" in text
        assert "bad()" not in text

    def test_drops_nav_footer(self):
        html = "<nav>Menu</nav><main>Content here</main><footer>Footer</footer>"
        text = html_to_text(html)
        assert "Content here" in text
        assert "Menu" not in text and "Footer" not in text

    def test_max_chars(self):
        assert len(html_to_text("<p>" + "x" * 100 + "</p>", max_chars=50)) == 50


class TestStorage:
    @pytest.fixture
    def storage(self, tmp_path):
        return Storage(seen_path=tmp_path / "seen.json",
                       csv_path=tmp_path / "archive.csv")

    def test_persistence_roundtrip(self, tmp_path):
        path = tmp_path / "seen.json"
        csv_path = tmp_path / "archive.csv"
        s1 = Storage(seen_path=path, csv_path=csv_path)
        s1.mark_seen("https://x.com/a?utm_source=y")
        s2 = Storage(seen_path=path, csv_path=csv_path)
        assert s2.is_seen("https://x.com/a")
        data = json.loads(path.read_text())
        assert data["version"] == 1
        assert "items" in data

    def test_filter_new(self, storage):
        items = [
            RawOpportunity(title="A", url="https://x.com/1"),
            RawOpportunity(title="B", url="https://x.com/2?utm_source=z"),
        ]
        storage.mark_seen("https://x.com/1")
        new, dupes = storage.filter_new(items)
        assert len(new) == 1 and new[0].title == "B"
        assert dupes == 1

    def test_record_match_csv(self, tmp_path):
        from src.models import EvaluatedOpportunity
        csv_path = tmp_path / "archive.csv"
        storage = Storage(seen_path=tmp_path / "seen.json", csv_path=csv_path)
        opp = EvaluatedOpportunity(
            is_relevant=True, category="MSc_Scholarship",
            title="Scholarship", organization="Uni",
            funding_or_pay="Full", deadline="2027-01-01",
            eligibility_summary="Open internationally",
            what_they_re_looking_for="Merit + need",
            match_score=90, key_requirements=["BSc CS", "TOEFL"],
            tailored_pitch_draft="Dear committee",
            direct_url="https://uni.edu/apply",
        )
        storage.record_match(opp)
        storage.record_match(opp)  # duplicate -> not appended
        with csv_path.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == 1
        assert rows[0]["title"] == "Scholarship"
        assert rows[0]["what_they_re_looking_for"] == "Merit + need"

    def test_load_matches_roundtrip(self, tmp_path):
        from src.models import EvaluatedOpportunity
        csv_path = tmp_path / "archive.csv"
        storage = Storage(seen_path=tmp_path / "seen.json", csv_path=csv_path)
        opp = EvaluatedOpportunity(
            is_relevant=True, category="Scholarship",
            title="Trustee Scholarship", organization="NCC",
            funding_or_pay="Full ride", deadline="2027-02-01",
            eligibility_summary="F-1 international, first-year",
            what_they_re_looking_for="Academic merit + financial need",
            match_score=86, key_requirements=["Merit award", "Need"],
            tailored_pitch_draft="", direct_url="https://ncc.edu/scholarship",
        )
        storage.record_match(opp)
        loaded = storage.load_matches()
        assert len(loaded) == 1
        assert loaded[0].title == "Trustee Scholarship"
        assert loaded[0].category == "Scholarship"
        assert loaded[0].key_requirements == ["Merit award", "Need"]


def test_feedback_dislike_suppression(tmp_path):
    from src.storage import Storage
    from src.models import RawOpportunity
    import json
    from datetime import datetime, timedelta, timezone

    seen = tmp_path / "seen.json"
    csv_p = tmp_path / "arch.csv"
    fb = tmp_path / "feedback.json"
    st = Storage(seen_path=seen, csv_path=csv_p, feedback_path=fb)

    url = "https://example.edu/scholarship"
    item = RawOpportunity(title="T", url=url)
    assert not st.is_disliked(url)

    st.record_feedback(url, "dislike", "T")
    assert st.is_disliked(url)
    assert not st.is_liked(url)
    # disliked items are filtered before evaluation
    kept = [i for i in [item] if not st.is_disliked(i.url)]
    assert kept == []

    # like overrides dislike (latest vote wins)
    st.record_feedback(url, "like", "T")
    assert st.is_liked(url)
    assert not st.is_disliked(url)

    # feedback persists across Storage instances
    st2 = Storage(seen_path=seen, csv_path=csv_p, feedback_path=fb)
    assert st2.is_liked(url)

    # dislike older than the suppression window expires
    data = json.loads(fb.read_text())
    old = (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()
    for v in data["votes"].values():
        v["vote"] = "dislike"
        v["ts"] = old
    fb.write_text(json.dumps(data))
    st3 = Storage(seen_path=seen, csv_path=csv_p, feedback_path=fb)
    assert not st3.is_disliked(url)
