"""Pydantic v2 schemas for the opportunity pipeline."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field


class RawOpportunity(BaseModel):
    """An opportunity as ingested from a source, before LLM evaluation."""

    title: str
    organization: str = ""
    url: str
    source: str = ""
    description: str = ""
    category_hint: str = ""
    mechanism: str = ""
    fetched_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


class EvaluatedOpportunity(BaseModel):
    """Structured output expected from the LLM evaluator (response_schema)."""

    is_relevant: bool = Field(
        description="True ONLY if it strictly meets all funding/pay and eligibility rules."
    )
    category: Literal[
        "BSc_Scholarship",
        "MSc_Scholarship",
        "Scholarship",
        "Financial_Aid",
        "Paid_Internship",
        "Remote_Job",
        "Fellowship_OpenSource",
        "Irrelevant",
    ]
    title: str
    organization: str
    funding_or_pay: str = Field(
        description="Exact details: e.g., '100% Tuition + Monthly Stipend + Flights' "
        "or '$35/hr' or 'Paid (amount unstated)'"
    )
    degree_level: str = Field(
        default="",
        description="e.g. 'Bachelor's', 'Master's', 'Internship', 'Full-Time'"
    )
    academic_cycle: str = Field(
        default="",
        description="Academic/hiring cycle: '2027/2028', '2028/2029', or 'Rolling'."
    )
    mobility_track: str = Field(
        default="",
        description="For jobs/internships: 'Global Remote' (100% location-"
        "independent) or 'Visa Sponsorship + Relocation to <country>'. "
        "Empty for scholarships."
    )
    location: str = Field(
        default="",
        description="Host institution/organization and country or 'Remote'."
    )
    summary: str = Field(
        default="",
        description="2-3 crisp sentences explaining the program and why it is "
        "prestigious/valuable, like a top-tier admissions advisor."
    )
    deadline: str = Field(
        description="YYYY-MM-DD if stated, or 'Rolling / Not specified'"
    )
    eligibility_summary: str = Field(
        description="Confirm international/Ethiopian eligibility and degree/skill fit."
    )
    match_score: int = Field(
        ge=0, le=100, description="0-100 score based on alignment with Shewit's profile."
    )
    key_requirements: list[str] = Field(
        description="3 concise bullet points of core requirements."
    )
    what_they_re_looking_for: str = Field(
        default="",
        description="1-2 sentence research summary of what the program/funder "
        "is looking for in candidates (merit, need, region, field of study, etc.)."
    )
    tailored_pitch_draft: str = Field(
        description="If match_score >= 85, write a compelling 4-5 sentence tailored "
        "cover letter / Statement of Purpose opening paragraph leveraging Shewit's "
        "Luwa Academy EdTech founder, Android/React/AI stack, and Ethiopian Math "
        "Olympiad background. Otherwise empty string."
    )
    discovery_mechanism: str = Field(
        default="",
        description="Leave empty — set by the pipeline from the fetch mechanism."
    )
    direct_url: str


class BatchEvaluationResult(BaseModel):
    """Wrapper for batched LLM evaluation — one call, N items."""
    evaluations: list[EvaluatedOpportunity]


class RunStats(BaseModel):
    """Statistics for a single hunt run."""

    fetched: int = 0
    prefetched_passed: int = 0
    llm_evaluated: int = 0
    new_matched: int = 0
    duplicates_skipped: int = 0
    rejected: int = 0
    llm_errors: int = 0
    started_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    finished_at: datetime | None = None
