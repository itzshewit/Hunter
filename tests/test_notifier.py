"""Tests for Telegram HTML formatting, escaping, and message chunking."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.models import EvaluatedOpportunity
from src.notifier import (
    CATEGORY_GROUPS,
    TelegramNotifier,
    chunk_message,
    format_opportunity,
)


def _opp(**over):
    base = dict(
        is_relevant=True, category="MSc_Scholarship",
        title="MSc <CS> & AI", organization="Uni & Co",
        funding_or_pay="Full tuition + stipend",
        deadline="2027-01-01",
        eligibility_summary="Open to Ethiopians & internationals",
        match_score=90,
        key_requirements=["BSc CS", "TOEFL 90+"],
        tailored_pitch_draft="Dear committee, I built Luwa Academy...",
        direct_url="https://uni.edu/apply?a=1&b=2",
    )
    base.update(over)
    return EvaluatedOpportunity(**base)


class TestFormat:
    def test_escapes_html(self):
        text = format_opportunity(_opp())
        assert "&lt;CS&gt;" in text
        assert "Uni &amp; Co" in text
        assert "<CS>" not in text

    def test_expandable_draft_for_high_score(self):
        text = format_opportunity(_opp(match_score=90))
        assert "blockquote expandable" in text
        assert "Luwa Academy" in text

    def test_no_draft_below_threshold(self):
        text = format_opportunity(_opp(match_score=80))
        assert "blockquote" not in text

    def test_header_tag(self):
        text = format_opportunity(_opp())
        assert "Master's Scholarship" in text
        assert "Match 90/100" in text
        assert "MSc <CS>" not in text  # title is escaped
        assert "&lt;CS&gt;" in text

    def test_what_they_re_looking_for_shown(self):
        text = format_opportunity(_opp(what_they_re_looking_for="Merit + need"))
        assert "Looking for: Merit + need" in text

    def test_new_template_fields(self):
        text = format_opportunity(_opp(
            degree_level="Master's", location="TU Delft, Netherlands",
            academic_cycle="2027/2028",
            summary="Prestigious EU-funded consortium award."))
        assert "Host / Location:" in text
        assert "Category:" in text
        assert "Academic / Hiring Cycle:" in text
        assert "2027/2028" in text
        assert "Funding & Benefits:" in text
        assert "Application Window / Deadline:" in text
        assert "Detailed Overview:" in text
        assert "Official Portal:" in text

    def test_funding_bullets_split(self):
        text = format_opportunity(_opp(
            funding_or_pay="Full tuition; monthly stipend; flights"))
        assert "• Full tuition" in text
        assert "• monthly stipend" in text

    def test_category_groups_cover_new_types(self):
        assert "Scholarship" in CATEGORY_GROUPS["scholarships"]
        assert "Financial_Aid" in CATEGORY_GROUPS["scholarships"]
        assert "MSc_Scholarship" in CATEGORY_GROUPS["scholarships"]
        assert "BSc_Scholarship" in CATEGORY_GROUPS["scholarships"]
        assert CATEGORY_GROUPS["jobs"] == {"Remote_Job"}
        assert "Paid_Internship" in CATEGORY_GROUPS["internships"]


class TestChunking:
    def test_short_message_single_chunk(self):
        assert chunk_message("hello") == ["hello"]

    def test_long_message_split(self):
        text = "\n".join(f"line {i} " + "x" * 100 for i in range(100))
        chunks = chunk_message(text, limit=1000)
        assert len(chunks) > 1
        assert all(len(c) <= 1000 for c in chunks)
        assert "".join(c + "\n" for c in chunks).replace("\n\n", "\n").find("line 0") >= 0

    def test_4096_boundary(self):
        text = "x" * 5000
        chunks = chunk_message(text, limit=4000)
        assert len(chunks) >= 2
        assert all(len(c) <= 4000 for c in chunks)


@pytest.mark.asyncio
async def test_send_chunks_and_sleeps():
    notifier = TelegramNotifier(token="t", chat_id="c")
    assert notifier.enabled

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json = MagicMock(return_value={})
    client = MagicMock()
    client.post = AsyncMock(return_value=fake_resp)
    client.aclose = AsyncMock()

    big = "x" * 9000
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("src.notifier.asyncio.sleep", AsyncMock())
        ok = await notifier.send(big, client=client)
    assert ok
    assert client.post.await_count >= 3  # 9000/4000 -> 3 chunks


@pytest.mark.asyncio
async def test_send_disabled_noop():
    notifier = TelegramNotifier(token="", chat_id="")
    assert not notifier.enabled
    assert await notifier.send("hi") is False
