"""LLM evaluator: Gemini 2.5 Flash primary, Groq fallback on 429/503."""

import asyncio
import json
import logging
import os

from .config import (
    CANDIDATE_PROFILE,
    GEMINI_API_KEY,
    GEMINI_MODEL,
    GROQ_API_KEY,
    GROQ_MODEL,
    LLM_PACING_SECONDS,
    LLM_TEMPERATURE,
    MATCH_SCORE_CUTOFF,
    MAX_ARTICLE_CHARS,
)
from .models import EvaluatedOpportunity, RawOpportunity
from .utils import AsyncRateLimiter, fetch_text

logger = logging.getLogger(__name__)

SYSTEM_INSTRUCTION = f"""You are an expert opportunity evaluator for a specific candidate.
Evaluate each opportunity strictly against the rules below.

CANDIDATE PROFILE:
{CANDIDATE_PROFILE}

STRICT EVALUATION RULES:
- Scholarships: Reject partial scholarships, tuition-only waivers without a
  living stipend (unless the program is one of the candidate's listed top
  target universities), or scholarships that exclude Ethiopia. Mark
  is_relevant=True ONLY if fully funded (tuition + living stipend/support)
  for a BSc or MSc in Computer Science / Software Engineering / AI / ECE.
- Internships & jobs: Reject unpaid roles and roles requiring physical
  relocation or US/EU work authorization with no remote global option.
  Must be PAID and open to remote / international candidates.
- Fellowships (GSoC, Outreachy, MLH): paid/stipended open-source programs are
  relevant; reject purely volunteer-unpaid ones.
- If the page text is insufficient to confirm funding or eligibility, be
  conservative: lower match_score and prefer is_relevant=False.
- match_score 0-100 based on alignment with the candidate's profile.
- Add +10 boost internally when the opportunity matches a listed target
  university or fellowship program.
- Only surface items where is_relevant == True and match_score >= {MATCH_SCORE_CUTOFF}.
- tailored_pitch_draft: only when match_score >= 85; a compelling 4-5 sentence
  tailored cover letter / SOP opening leveraging the Luwa Academy EdTech
  founder story, Android/React/AI stack, and Ethiopian Math Olympiad
  background. Otherwise return an empty string.
- direct_url: copy the opportunity URL exactly.
"""


class LlmEvaluator:
    def __init__(self, gemini_api_key: str | None = None,
                 groq_api_key: str | None = None):
        self.gemini_key = gemini_api_key or GEMINI_API_KEY
        self.groq_key = groq_api_key or GROQ_API_KEY
        self.limiter = AsyncRateLimiter(LLM_PACING_SECONDS)
        self._gemini_client = None
        self._groq_client = None

    # ---------- client setup ----------
    def _get_gemini(self):
        if self._gemini_client is None and self.gemini_key:
            from google import genai
            self._gemini_client = genai.Client(api_key=self.gemini_key)
        return self._gemini_client

    def _get_groq(self):
        if self._groq_client is None and self.groq_key:
            from openai import AsyncOpenAI
            self._groq_client = AsyncOpenAI(
                api_key=self.groq_key,
                base_url="https://api.groq.com/openai/v1",
            )
        return self._groq_client

    # ---------- prompt ----------
    @staticmethod
    def build_prompt(item: RawOpportunity, page_text: str = "") -> str:
        page = page_text.strip()[:MAX_ARTICLE_CHARS] or "(no page text available)"
        return (
            "Evaluate this opportunity for the candidate.\n\n"
            f"Title: {item.title}\n"
            f"Organization: {item.organization}\n"
            f"URL: {item.url}\n"
            f"Source: {item.source}\n"
            f"Hint: {item.category_hint}\n"
            f"Snippet: {item.description[:1500]}\n\n"
            f"Full page text (truncated):\n{page}\n"
        )

    # ---------- evaluation ----------
    async def evaluate(self, item: RawOpportunity,
                       page_text: str = "") -> EvaluatedOpportunity | None:
        """Evaluate one item. Returns EvaluatedOpportunity or None on total failure."""
        await self.limiter.wait()
        prompt = self.build_prompt(item, page_text)

        # Try Gemini first
        gemini = self._get_gemini()
        if gemini is not None:
            try:
                result = await self._call_gemini(gemini, prompt)
                return EvaluatedOpportunity.model_validate(result)
            except Exception as exc:
                if _is_rate_limit(exc):
                    logger.warning("Gemini rate-limited (429/503); falling back to Groq")
                else:
                    logger.warning("Gemini call failed: %s", exc)

        # Groq fallback
        groq = self._get_groq()
        if groq is not None:
            try:
                await self.limiter.wait()
                result = await self._call_groq(groq, prompt)
                return EvaluatedOpportunity.model_validate(result)
            except Exception as exc:
                logger.error("Groq fallback failed: %s", exc)

        if gemini is None and groq is None:
            logger.error("No LLM API keys configured; cannot evaluate.")
        return None

    async def _call_gemini(self, client, prompt: str) -> dict:
        from google.genai import types

        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=EvaluatedOpportunity,
            temperature=LLM_TEMPERATURE,
            system_instruction=SYSTEM_INSTRUCTION,
        )
        resp = await client.aio.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=config,
        )
        text = resp.text
        return json.loads(text) if isinstance(text, str) else text

    async def _call_groq(self, client, prompt: str) -> dict:
        # Build a JSON schema hint for Groq (no native structured outputs guarantee)
        schema_hint = json.dumps(EvaluatedOpportunity.model_json_schema(), indent=0)
        messages = [
            {"role": "system", "content": SYSTEM_INSTRUCTION +
             "\nRespond ONLY with a JSON object matching this schema:\n" + schema_hint},
            {"role": "user", "content": prompt},
        ]
        resp = await client.chat.completions.create(
            model=GROQ_MODEL,
            messages=messages,
            temperature=LLM_TEMPERATURE,
            response_format={"type": "json_object"},
        )
        content = resp.choices[0].message.content
        return json.loads(content)


def _is_rate_limit(exc: Exception) -> bool:
    """Detect HTTP 429/503 style errors across google-genai & httpx exceptions."""
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status in (429, 503):
        return True
    msg = str(exc).lower()
    return "429" in msg or "503" in msg or "resource_exhausted" in msg or "rate" in msg


class MockEvaluator:
    """Deterministic stand-in used for --dry-run when no LLM keys are configured.
    Returns a plausible mid-score evaluation so the pipeline can be verified
    end-to-end without spending API quota."""

    async def evaluate(self, item: RawOpportunity,
                       page_text: str = "") -> EvaluatedOpportunity:
        await asyncio.sleep(0)
        text = f"{item.title} {item.description}".lower()
        is_scholarship = any(k in text for k in ("scholarship", "master", "bachelor", "fully funded"))
        return EvaluatedOpportunity(
            is_relevant=True,
            category="MSc_Scholarship" if is_scholarship else "Remote_Job",
            title=item.title,
            organization=item.organization or "Unknown",
            funding_or_pay="Mock: funding details unavailable (dry-run)",
            deadline="Rolling / Not specified",
            eligibility_summary="Mock evaluation — eligibility not verified (dry-run).",
            match_score=78,
            key_requirements=["See original listing", "Verify eligibility", "Check deadline"],
            tailored_pitch_draft="",
            direct_url=item.url,
        )


async def enrich_with_page_text(item: RawOpportunity) -> str:
    """Fetch the opportunity's detail page and return cleaned text (<=7000 chars)."""
    if not item.url:
        return ""
    return await fetch_text(item.url, max_chars=MAX_ARTICLE_CHARS)
