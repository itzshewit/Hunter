"""Tests for LLM evaluator: schema validation & Gemini->Groq 429 fallback."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.llm_evaluator import LlmEvaluator, _is_rate_limit
from src.models import EvaluatedOpportunity, RawOpportunity


VALID_EVAL = {
    "is_relevant": True,
    "category": "MSc_Scholarship",
    "title": "MSc CS Scholarship",
    "organization": "Test University",
    "funding_or_pay": "100% tuition + stipend",
    "deadline": "2027-03-01",
    "eligibility_summary": "Open to international students incl. Ethiopia",
    "match_score": 88,
    "key_requirements": ["BSc in CS", "TOEFL", "Strong academics"],
    "tailored_pitch_draft": "Dear committee...",
    "direct_url": "https://uni.edu/apply",
}


def _item():
    return RawOpportunity(title="MSc Scholarship", organization="Uni",
                          url="https://uni.edu/x", description="fully funded")


class _RateLimitError(Exception):
    status_code = 429


@pytest.mark.asyncio
async def test_gemini_success():
    evaluator = LlmEvaluator(gemini_api_key="k", groq_api_key="")
    fake_resp = MagicMock()
    fake_resp.text = json.dumps(VALID_EVAL)
    fake_client = MagicMock()
    fake_client.aio.models.generate_content = AsyncMock(return_value=fake_resp)
    evaluator._gemini_client = fake_client

    result = await evaluator.evaluate(_item(), page_text="page")
    assert isinstance(result, EvaluatedOpportunity)
    assert result.match_score == 88
    fake_client.aio.models.generate_content.assert_awaited_once()


@pytest.mark.asyncio
async def test_gemini_429_falls_back_to_groq():
    evaluator = LlmEvaluator(gemini_api_key="k", groq_api_key="g")
    fake_gemini = MagicMock()
    fake_gemini.aio.models.generate_content = AsyncMock(
        side_effect=_RateLimitError("429 quota exceeded"))
    evaluator._gemini_client = fake_gemini

    fake_groq_resp = MagicMock()
    fake_groq_resp.choices = [MagicMock(
        message=MagicMock(content=json.dumps(VALID_EVAL)))]
    fake_groq = MagicMock()
    fake_groq.chat.completions.create = AsyncMock(return_value=fake_groq_resp)
    evaluator._groq_client = fake_groq

    result = await evaluator.evaluate(_item())
    assert result is not None
    assert result.is_relevant is True
    fake_groq.chat.completions.create.assert_awaited_once()


@pytest.mark.asyncio
async def test_no_keys_returns_none():
    evaluator = LlmEvaluator(gemini_api_key="", groq_api_key="")
    evaluator._gemini_client = None
    evaluator._groq_client = None
    result = await evaluator.evaluate(_item())
    assert result is None


def test_is_rate_limit_detection():
    assert _is_rate_limit(_RateLimitError("x"))
    e = Exception("HTTP 503 service unavailable")
    assert _is_rate_limit(e)
    assert not _is_rate_limit(Exception("connection refused"))


def test_schema_rejects_bad_score():
    bad = dict(VALID_EVAL, match_score=150)
    with pytest.raises(Exception):
        EvaluatedOpportunity.model_validate(bad)


def test_build_prompt_includes_profile():
    prompt = LlmEvaluator.build_prompt(_item(), "some page text")
    assert "some page text" in prompt
    assert "uni.edu" in prompt
