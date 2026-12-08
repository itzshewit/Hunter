"""LLM evaluator: Gemini 2.5 Flash primary, Groq fallback on 429/503."""

import asyncio
import json
import logging
import os

from .config import (
    CANDIDATE_PROFILE,
    GEMINI_API_KEY,
    GEMINI_MODEL,
    GEMINI_MODEL_FALLBACKS,
    GROQ_API_KEY,
    GROQ_MODEL,
    LLM_PACING_SECONDS,
    LLM_TEMPERATURE,
    MATCH_SCORE_CUTOFF,
    MAX_ARTICLE_CHARS,
)
from .models import BatchEvaluationResult, EvaluatedOpportunity, RawOpportunity
from .utils import AsyncRateLimiter, fetch_page_context

logger = logging.getLogger(__name__)

def _system_instruction() -> str:
    from datetime import date
    today = date.today().isoformat()
    return f"""You are an elite Global Opportunity Hunter evaluating opportunities
for a specific candidate. Today is {today}.

SEARCH PILLARS (prioritize these):
ANTI-BIAS DIRECTIVE: never settle for only famous flagship programs
(Chevening, Fulbright, Berea, Google). Prioritize lesser-known, high-value,
genuine opportunities — regional university endowments, departmental
fellowships, niche bilateral agreements, mid-sized remote-first companies,
hidden visa-sponsoring employers. Leave discovery_mechanism empty; the
pipeline sets it.
1. University-specific merit & need-based awards (trustee scholarships,
   presidential awards, "Leader of Tomorrow"-style international awards).
2. Government & bilateral diplomatic scholarships (ICCR India, Turkiye
   Burslari, Stipendium Hungaricum, MEXT Japan, Chevening UK, DAAD Germany,
   CSC China, Mastercard Foundation Scholars, Commonwealth, Erasmus Mundus).
3. International paid internships & fellowships (UN/UNDP/UNICEF, CERN,
   Google STEP/SWE, World Bank Africa Fellowship, YALI, Mandela Washington,
   AfDB, GSoC, Outreachy, MLH).
4. Global jobs & visa-sponsored roles: entry-level / graduate-trainee /
   contract tech roles, remote or with relocation sponsorship.

STRICT EVALUATION RULES:
- STRICT CYCLE WINDOW: only surface opportunities for the 2027/2028 or
  2028/2029 academic/hiring cycles (or explicitly "Rolling"/year-round
  programs). Discard expired 2025/2026 deadlines unless the page explicitly
  announces the upcoming 2027/2028 opening. Set academic_cycle accordingly
  ("2027/2028", "2028/2029", or "Rolling").
- ACTIVE STATUS ONLY: compare the application deadline against today ({today}).
  If the deadline has already passed, set is_relevant=False UNLESS the page
  explicitly announces dates for the next cycle.
- NEVER invent or guess URLs: direct_url must be copied exactly from the
  provided URL/source text.
- OFFICIAL SOURCES: prefer official .edu / .gov / .org / .int / verified
  corporate career domains. Do not present third-party aggregator blog links
  as the official portal — if only an aggregator link exists, keep it but
  lower confidence via match_score.
- FUNDING TRANSPARENCY: funding_or_pay must state exactly what is covered —
  tuition, monthly stipend amount, airfare, accommodation, health insurance,
  or application-fee waiver — based on the page text.
- INTERNATIONAL ELIGIBILITY: verify Ethiopia / developing-country / F-1/J-1
  applicants are eligible. If the opportunity excludes international
  applicants, set is_relevant=False immediately.
- RICH NARRATIVE: replicate institutional depth — specify student visa
  status (F-1/J-1), GPA/academic prerequisites, financial-need requirements,
  renewal conditions (e.g. "renewable up to 4 years with satisfactory
  academic progress"), and exact funding breakdowns. Populate
  what_they_re_looking_for and summary with this detail; never write vague
  one-liners.
- degree_level: "Bachelor's", "Master's", "Internship", or "Full-Time".
- location: host institution/organization and country, or "Remote".
- summary: 3-4 crisp sentences on what the program is, its prestige,
  selection criteria, renewal terms and application process — clarity of a
  top-tier admissions advisor. Highlight hidden gems (automatic full-ride
  consideration, no application fee).

CANDIDATE PROFILE:
{CANDIDATE_PROFILE}

STRICT EVALUATION RULES:
- Scholarships / educational funding: this includes scholarships, grants,
  bursaries, financial aid, teaching/research assistantships, and special or
  limited awards (e.g. a single named award at one university). Reject partial
  awards, tuition-only waivers without living support (unless a listed top
  target university), or funding that excludes Ethiopia. Mark
  is_relevant=True ONLY if it meaningfully funds a BSc (Bachelor's, incl.
  transfer/direct-entry) or MSc in Computer Science / Software Engineering /
  AI / ECE — tuition + living stipend/support preferred; a renewable award
  covering full costs counts.
- Populate what_they_re_looking_for with a short research summary (e.g.
  "awarded on academic merit + demonstrated financial need, renewable 4 years,
  for one first-year F-1 international student") based on the page text.
- Internships & jobs (REMOTE & RELOCATION-SPONSORED MODULE): a role is
  relevant ONLY if it meets AT LEAST ONE of: (a) 100% location-independent
  remote work legally performable from Ethiopia/Africa via contractor/EOR
  agreement, or (b) explicit visa sponsorship AND relocation assistance
  (e.g. UK Skilled Worker, EU Blue Card, US H-1B/O-1/J-1, Canadian LMIA/GTS,
  UN/G-4/diplomatic visas). Populate mobility_track accordingly:
  "Global Remote" or "Visa Sponsorship + Relocation to <country>".
  STRICT EXCLUSIONS — set is_relevant=False for listings containing
  "must be authorized to work in [country] without sponsorship", "will not
  sponsor visas now or in the future", or "remote (US/UK/EU residents only)"
  unless explicit visa relocation is offered. Unpaid internships rejected
  (UN/multilateral roles only if no paid alternative exists, clearly
  labeled). Paid and open to remote / international candidates.
- Fellowships (GSoC, Outreachy, MLH, LFX): paid/stipended open-source
  programs are relevant; reject purely volunteer-unpaid ones.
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
        return self.groq_key or None  # Groq is called via plain httpx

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

        # Groq fallback (plain httpx, OpenAI-compatible endpoint)
        if self.groq_key:
            try:
                await self.limiter.wait()
                result = await self._call_groq(prompt)
                return EvaluatedOpportunity.model_validate(result)
            except Exception as exc:
                logger.error("Groq fallback failed: %s", exc)

        if gemini is None and not self.groq_key:
            logger.error("No LLM API keys configured; cannot evaluate.")
        return None

    # ---------- batched evaluation (throughput multiplier) ----------
    async def evaluate_batch(
        self, items: list[tuple["RawOpportunity", str]]
    ) -> list["EvaluatedOpportunity | None"]:
        """Evaluate several items in ONE LLM call. Falls back to per-item
        evaluation if the batch response is malformed."""
        if not items:
            return []
        if len(items) == 1:
            item, text = items[0]
            return [await self.evaluate(item, text)]

        await self.limiter.wait()
        prompt = self._build_batch_prompt(items)

        gemini = self._get_gemini()
        if gemini is not None:
            try:
                return await self._call_gemini_batch(gemini, prompt, len(items))
            except Exception as exc:
                logger.warning("Gemini batch call failed (%s); per-item fallback",
                               exc)

        if self.groq_key:
            try:
                await self.limiter.wait()
                return await self._call_groq_batch(prompt, len(items))
            except Exception as exc:
                logger.warning("Groq batch call failed (%s); per-item fallback", exc)

        out = []
        for item, text in items:
            try:
                out.append(await self.evaluate(item, text))
            except Exception:
                out.append(None)
        return out

    @staticmethod
    def _build_batch_prompt(items: list[tuple["RawOpportunity", str]]) -> str:
        parts = [
            "Evaluate EACH of the following opportunities for the candidate.\n"
            "Return a JSON object {\"evaluations\": [...]} with EXACTLY one "
            "evaluation object per item, IN THE SAME ORDER. Items that are not "
            "relevant still need a full evaluation object with is_relevant=false "
            "and match_score=0.\n"
        ]
        for i, (item, page_text) in enumerate(items):
            page = page_text.strip()[:1800] or "(no page text available)"
            parts.append(
                f"\n--- ITEM {i} ---\n"
                f"Title: {item.title}\n"
                f"Organization: {item.organization}\n"
                f"URL: {item.url}\n"
                f"Source: {item.source}\n"
                f"Hint: {item.category_hint}\n"
                f"Snippet: {item.description[:800]}\n"
                f"Page text: {page}\n"
            )
        return "".join(parts)

    async def _call_gemini_batch(self, client, prompt: str,
                                 expected: int) -> list:
        from google.genai import types

        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=BatchEvaluationResult,
            temperature=LLM_TEMPERATURE,
            system_instruction=_system_instruction(),
        )
        candidates = [GEMINI_MODEL] + [
            m for m in GEMINI_MODEL_FALLBACKS if m != GEMINI_MODEL
        ]
        last_exc: Exception | None = None
        for model in candidates:
            try:
                resp = await client.aio.models.generate_content(
                    model=model, contents=prompt, config=config,
                )
                parsed = BatchEvaluationResult.model_validate_json(resp.text)
                return _pad_evaluations(parsed.evaluations, expected)
            except Exception as exc:
                last_exc = exc
                if "404" in str(exc) or "NOT_FOUND" in str(exc).upper():
                    continue
                raise
        raise last_exc  # type: ignore[misc]

    async def _call_groq_batch(self, prompt: str,
                               expected: int) -> list:
        import httpx

        schema_hint = json.dumps(
            BatchEvaluationResult.model_json_schema(), indent=0)
        payload = {
            "model": GROQ_MODEL,
            "messages": [
                {"role": "system", "content": _system_instruction() +
                 "\nRespond ONLY with a JSON object matching this schema:\n" + schema_hint},
                {"role": "user", "content": prompt},
            ],
            "temperature": LLM_TEMPERATURE,
            "response_format": {"type": "json_object"},
        }
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.groq_key}"},
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
        parsed = BatchEvaluationResult.model_validate_json(
            data["choices"][0]["message"]["content"])
        return _pad_evaluations(parsed.evaluations, expected)

    async def _call_gemini(self, client, prompt: str) -> dict:
        from google.genai import types

        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=EvaluatedOpportunity,
            temperature=LLM_TEMPERATURE,
            system_instruction=_system_instruction(),
        )
        candidates = [GEMINI_MODEL] + [
            m for m in GEMINI_MODEL_FALLBACKS if m != GEMINI_MODEL
        ]
        last_exc: Exception | None = None
        for model in candidates:
            try:
                resp = await client.aio.models.generate_content(
                    model=model, contents=prompt, config=config,
                )
                text = resp.text
                return json.loads(text) if isinstance(text, str) else text
            except Exception as exc:
                last_exc = exc
                # Only walk the fallback list on model-not-found; surface
                # rate limits / auth errors immediately.
                if "404" in str(exc) or "NOT_FOUND" in str(exc).upper():
                    logger.warning("Gemini model %s unavailable; trying next", model)
                    continue
                raise
        raise last_exc  # type: ignore[misc]

    async def _call_groq(self, prompt: str) -> dict:
        """Call Groq's OpenAI-compatible chat completions endpoint via httpx."""
        import httpx

        schema_hint = json.dumps(EvaluatedOpportunity.model_json_schema(), indent=0)
        payload = {
            "model": GROQ_MODEL,
            "messages": [
                {"role": "system", "content": _system_instruction() +
                 "\nRespond ONLY with a JSON object matching this schema:\n" + schema_hint},
                {"role": "user", "content": prompt},
            ],
            "temperature": LLM_TEMPERATURE,
            "response_format": {"type": "json_object"},
        }
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.groq_key}"},
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
        return json.loads(data["choices"][0]["message"]["content"])


def _pad_evaluations(evals: list, expected: int) -> list:
    """Normalize a batch response to exactly `expected` slots (None-padded)."""
    out = list(evals[:expected])
    while len(out) < expected:
        out.append(None)
    return out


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
            degree_level="Internship" if not is_scholarship else "Master's",
            academic_cycle="Rolling",
            mobility_track="Global Remote" if not is_scholarship else "",
            location="Remote",
            summary="Mock summary — see original listing (dry-run).",
            eligibility_summary="Mock evaluation — eligibility not verified (dry-run).",
            match_score=78,
            key_requirements=["See original listing", "Verify eligibility", "Check deadline"],
            what_they_re_looking_for="Mock summary — see original listing (dry-run).",
            tailored_pitch_draft="",
            direct_url=item.url,
        )

    async def evaluate_batch(self, items):
        return [await self.evaluate(item, text) for item, text in items]


async def enrich_with_page_text(item: RawOpportunity) -> str:
    """Fetch the opportunity's detail page and return cleaned text + any
    schema.org structured data (<= ~14000 chars total)."""
    if not item.url:
        return ""
    return await fetch_page_context(item.url)
