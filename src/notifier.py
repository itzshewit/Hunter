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


def format_opportunity(opp) -> str:
    """Format an EvaluatedOpportunity as Telegram HTML."""
    emoji, label = _CATEGORY_META.get(opp.category, ("✨", "OPPORTUNITY"))
    lines = [
        f"{emoji} <b>[{_esc(label)} | Score: {opp.match_score}/100]</b>",
        "",
        f"<b>{_esc(opp.title)}</b>",
        f"🏢 <i>{_esc(opp.organization)}</i>",
        "",
        f"💰 <b>Funding/Pay:</b> {_esc(opp.funding_or_pay)}",
        f"⏰ <b>Deadline:</b> {_esc(opp.deadline)}",
        "",
    ]
    if opp.eligibility_summary:
        lines.append(f"✅ <b>Eligibility:</b> {_esc(opp.eligibility_summary)}")
        lines.append("")
    looking_for = opp.what_they_re_looking_for or ""
    if looking_for:
        lines.append(f"🔍 <b>What they're looking for:</b> {_esc(looking_for)}")
        lines.append("")
    reqs = [r for r in (opp.key_requirements or []) if r]
    if reqs:
        lines.append("<b>Key Requirements:</b>")
        for req in reqs[:5]:
            lines.append(f"• {_esc(req)}")
        lines.append("")
    lines += [
        "",
        f"🔗 <a href=\"{_esc(opp.direct_url)}\">Apply / Details</a>",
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

    async def send(self, text: str, client: httpx.AsyncClient | None = None) -> bool:
        """Send an HTML message, chunking as needed. Returns True if all sent."""
        if not self.enabled:
            logger.warning("Telegram not configured; skipping notification.")
            return False
        owns = client is None
        if owns:
            client = httpx.AsyncClient(timeout=20.0)
        ok = True
        try:
            for chunk in chunk_message(text):
                ok_chunk = await self._send_chunk(client, chunk)
                ok = ok and ok_chunk
                await asyncio.sleep(1.0)  # respect Telegram rate limits
        finally:
            if owns:
                await client.aclose()
        return ok

    async def _send_chunk(self, client: httpx.AsyncClient, text: str,
                          retries: int = 3) -> bool:
        url = f"{_API_BASE}/bot{self.token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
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
