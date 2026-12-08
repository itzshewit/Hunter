"""Telegram Bot API delivery: HTML formatting, escaping, chunking, retry."""

import asyncio
import html
import logging

import httpx

from .config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

logger = logging.getLogger(__name__)

MAX_MSG_LEN = 4000  # stay safely under Telegram's 4096 cap
_API_BASE = "https://api.telegram.org"

_CATEGORY_META = {
    "MSc_Scholarship": ("🎓", "MSc SCHOLARSHIP"),
    "BSc_Scholarship": ("🏛️", "BSc SCHOLARSHIP"),
    "Scholarship": ("🎓", "SCHOLARSHIP"),
    "Financial_Aid": ("💰", "FINANCIAL AID / FUNDING"),
    "Paid_Internship": ("💻", "PAID INTERNSHIP"),
    "Remote_Job": ("🌍", "REMOTE JOB"),
    "Fellowship_OpenSource": ("🌐", "FELLOWSHIP / OPEN SOURCE"),
    "Irrelevant": ("❓", "OPPORTUNITY"),
}

# Button category -> EvaluatedOpportunity.category values
CATEGORY_GROUPS = {
    "scholarships": {"BSc_Scholarship", "MSc_Scholarship", "Scholarship", "Financial_Aid"},
    "jobs": {"Remote_Job"},
    "internships": {"Paid_Internship", "Fellowship_OpenSource"},
}

GROUP_LABELS = {
    "scholarships": ("🎓", "SCHOLARSHIPS & FUNDING"),
    "jobs": ("🌍", "REMOTE JOBS"),
    "internships": ("💻", "PAID INTERNSHIPS & FELLOWSHIPS"),
}


def _esc(s: object) -> str:
    return html.escape(str(s or ""), quote=False)


_DEGREE_EMOJI = {
    "BSc_Scholarship": "🎓",
    "Scholarship": "🎓",
    "Financial_Aid": "🎓",
    "MSc_Scholarship": "🏛️",
    "Paid_Internship": "💼",
    "Fellowship_OpenSource": "💼",
    "Remote_Job": "🌍",
    "Irrelevant": "✨",
}

_SPEC_CATEGORY = {
    "BSc_Scholarship": "Bachelor's",
    "Scholarship": "Bachelor's / Master's",
    "Financial_Aid": "Scholarship / Funding",
    "MSc_Scholarship": "Master's",
    "Paid_Internship": "Internship",
    "Fellowship_OpenSource": "Internship / Fellowship",
    "Remote_Job": "Job",
    "Irrelevant": "Opportunity",
}

_CATEGORY_LABEL = {
    "BSc_Scholarship": "Bachelor's Scholarship",
    "Scholarship": "Scholarship",
    "Financial_Aid": "Financial Aid / Funding",
    "MSc_Scholarship": "Master's Scholarship",
    "Paid_Internship": "Paid Internship",
    "Fellowship_OpenSource": "Fellowship",
    "Remote_Job": "Job",
    "Irrelevant": "Opportunity",
}


def _bullets(text: str) -> list[str]:
    """Split a funding/pay description into bullet items."""
    parts = []
    for chunk in str(text or "").replace("•", ";").split(";"):
        chunk = chunk.strip(" -•\n")
        if chunk:
            parts.append(chunk)
    return parts or ([str(text)] if text else [])


_JOB_CATEGORIES = {"Remote_Job", "Paid_Internship", "Fellowship_OpenSource"}

_TYPE_LABEL = {
    "Remote_Job": "Full-Time Job",
    "Paid_Internship": "Paid Internship",
    "Fellowship_OpenSource": "Fellowship / Internship",
}


def _format_job_card(opp) -> str:
    """Career-module card: mobility track, compensation, why-it-fits."""
    host = opp.organization or "Unknown"
    lines = [
        f"💼 <b>{_esc(opp.title)} – {_esc(host)}</b>",
        f"<i>{_esc(_CATEGORY_LABEL.get(opp.category, 'JOB'))} · Match {_esc(opp.match_score)}/100</i>",
        "",
        f"🏷️ <b>Type:</b> {_esc(_TYPE_LABEL.get(opp.category, 'Role'))}"
        + (f" · {_esc(opp.degree_level)}" if opp.degree_level else ""),
    ]
    if opp.discovery_mechanism:
        lines.append(f"🧭 <b>Discovery Mechanism:</b> {_esc(opp.discovery_mechanism)}")
    if opp.mobility_track:
        track = opp.mobility_track
        icon = "🌍" if "remote" in track.lower() else "✈️"
        lines.append(f"{icon} <b>Mobility Track:</b> {_esc(track)}")
    if opp.academic_cycle:
        lines.append(f"📅 <b>Cycle / Start Date:</b> {_esc(opp.academic_cycle)}")
    if opp.location:
        lines.append(f"📍 <b>Location:</b> {_esc(opp.location)}")
    benefits = _bullets(opp.funding_or_pay)
    if benefits:
        lines.append("💰 <b>Compensation & Perks:</b>")
        for b in benefits[:6]:
            lines.append(f"  • {_esc(b)}")
    elig_parts = []
    if opp.eligibility_summary:
        elig_parts.append(opp.eligibility_summary)
    if opp.what_they_re_looking_for:
        elig_parts.append("Looking for: " + opp.what_they_re_looking_for)
    if elig_parts:
        lines.append("✅ <b>Eligibility:</b> " + _esc(" ".join(elig_parts)))
    if opp.deadline:
        lines.append(f"⏰ <b>Deadline / Status:</b> {_esc(opp.deadline)}")
    if opp.summary:
        lines += ["", f"💡 <b>Why It Fits:</b> {_esc(opp.summary)}"]
    reqs = [r for r in (opp.key_requirements or []) if r]
    if reqs:
        lines += ["", "<b>Requirements:</b>"]
        for req in reqs[:5]:
            lines.append(f"• {_esc(req)}")
    lines += [
        "",
        f"🔗 <b>Official Link:</b> <a href=\"{_esc(opp.direct_url)}\">{_esc(opp.direct_url)}</a>",
    ]
    if opp.match_score >= 85 and opp.tailored_pitch_draft:
        lines += [
            "",
            "<b>✍️ Tailored Pitch Draft (copy-paste):</b>",
            f"<blockquote expandable>{_esc(opp.tailored_pitch_draft)}</blockquote>",
        ]
    return "\n".join(lines)


def format_opportunity(opp) -> str:
    """Format an EvaluatedOpportunity as Telegram HTML (advisor-style card)."""
    if opp.category in _JOB_CATEGORIES:
        return _format_job_card(opp)
    emoji = _DEGREE_EMOJI.get(opp.category, "✨")
    label = _CATEGORY_LABEL.get(opp.category, "OPPORTUNITY")
    host = opp.organization or "Unknown"
    lines = [
        f"{emoji} <b>{_esc(opp.title)} – {_esc(host)}</b>",
        f"<i>{_esc(label)} · Match {_esc(opp.match_score)}/100</i>",
        "",
    ]
    if opp.location or opp.organization:
        lines.append(f"📍 <b>Host / Location:</b> {_esc(opp.location or host)}")
    cat = opp.degree_level or _SPEC_CATEGORY.get(opp.category, label)
    lines.append(f"🎓 <b>Category:</b> {_esc(cat)}")
    if opp.discovery_mechanism:
        lines.append(f"🧭 <b>Discovery Mechanism:</b> {_esc(opp.discovery_mechanism)}")
    if opp.academic_cycle:
        lines.append(f"📅 <b>Academic / Hiring Cycle:</b> {_esc(opp.academic_cycle)}")
    benefits = _bullets(opp.funding_or_pay)
    if benefits:
        lines.append("💰 <b>Funding & Benefits:</b>")
        for b in benefits[:6]:
            lines.append(f"  • {_esc(b)}")
    elig_parts = []
    if opp.eligibility_summary:
        elig_parts.append(opp.eligibility_summary)
    if opp.what_they_re_looking_for:
        elig_parts.append("Looking for: " + opp.what_they_re_looking_for)
    if elig_parts:
        lines.append("✅ <b>Eligibility:</b> " + _esc(" ".join(elig_parts)))
    if opp.deadline:
        lines.append(f"⏰ <b>Application Window / Deadline:</b> {_esc(opp.deadline)}")
    if opp.summary:
        lines += ["", f"📝 <b>Detailed Overview:</b> {_esc(opp.summary)}"]
    reqs = [r for r in (opp.key_requirements or []) if r]
    if reqs:
        lines += ["", "<b>Requirements:</b>"]
        for req in reqs[:5]:
            lines.append(f"• {_esc(req)}")
    lines += [
        "",
        f"🔗 <b>Official Portal:</b> <a href=\"{_esc(opp.direct_url)}\">{_esc(opp.direct_url)}</a>",
    ]
    if opp.match_score >= 85 and opp.tailored_pitch_draft:
        lines += [
            "",
            "<b>✍️ Tailored Pitch Draft (copy-paste):</b>",
            f"<blockquote expandable>{_esc(opp.tailored_pitch_draft)}</blockquote>",
        ]
    return "\n".join(lines)


def format_run_summary(stats, new_items: list) -> str:
    lines = [
        "🤖 <b>Opportunity Hunter — Run Summary</b>",
        "",
        f"Fetched: {stats.fetched} | Prefilter passed: {stats.prefetched_passed}",
        f"LLM evaluated: {stats.llm_evaluated} | New matches: {stats.new_matched}",
        f"Duplicates skipped: {stats.duplicates_skipped} | Rejected: {stats.rejected}",
        f"LLM errors: {stats.llm_errors}",
        "",
    ]
    for opp in new_items[:10]:
        emoji, _ = _CATEGORY_META.get(opp.category, ("✨", ""))
        lines.append(f"{emoji} {_esc(opp.title)} — {_esc(opp.organization)} "
                     f"(Score {opp.match_score})")
    return "\n".join(lines)


def chunk_message(text: str, limit: int = MAX_MSG_LEN) -> list[str]:
    """Split a message into <=limit chunks on line boundaries, hard-splitting
    any single line longer than the limit."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append(current.rstrip("\n"))
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit and current:
            chunks.append(current.rstrip("\n"))
            current = line
        else:
            current += line
    if current:
        chunks.append(current.rstrip("\n"))
    return chunks


class TelegramNotifier:
    def __init__(self, token: str | None = None, chat_id: str | None = None):
        from .config import TELEGRAM_BOT_TOKEN as _t, TELEGRAM_CHAT_ID as _c
        self.token = token or _t
        self.chat_id = chat_id or _c
        self.enabled = bool(self.token and self.chat_id)

    async def send(self, text: str, client: httpx.AsyncClient | None = None,
                   reply_markup: dict | None = None) -> bool:
        """Send an HTML message, chunking as needed. Returns True if all sent."""
        if not self.enabled:
            logger.warning("Telegram not configured; skipping notification.")
            return False
        owns = client is None
        if owns:
            client = httpx.AsyncClient(timeout=20.0)
        ok = True
        try:
            chunks = chunk_message(text)
            for i, chunk in enumerate(chunks):
                # keyboard rides on the last chunk only
                markup = reply_markup if i == len(chunks) - 1 else None
                ok_chunk = await self._send_chunk(client, chunk, markup)
                ok = ok and ok_chunk
                await asyncio.sleep(1.0)  # respect Telegram rate limits
        finally:
            if owns:
                await client.aclose()
        return ok

    async def _send_chunk(self, client: httpx.AsyncClient, text: str,
                          reply_markup: dict | None = None,
                          retries: int = 3) -> bool:
        url = f"{_API_BASE}/bot{self.token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        for attempt in range(retries):
            try:
                resp = await client.post(url, json=payload)
                if resp.status_code == 200:
                    return True
                logger.warning("Telegram API %s: %s", resp.status_code, resp.text[:300])
                if resp.status_code == 429:
                    retry_after = resp.json().get("parameters", {}).get("retry_after", 2)
                    await asyncio.sleep(float(retry_after) + 1)
                    continue
                if resp.status_code >= 500:
                    await asyncio.sleep(2 ** attempt)
                    continue
                return False  # 4xx other than 429: don't retry
            except Exception as exc:
                logger.warning("Telegram send error (attempt %d): %s", attempt + 1, exc)
                await asyncio.sleep(2 ** attempt)
        return False
