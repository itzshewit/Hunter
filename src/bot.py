"""Interactive Telegram bot: inline buttons -> categorized opportunity results.

Runs in --once mode from a scheduled GitHub Action (every 5 min): polls
getUpdates, persists the offset in data/telegram_state.json, answers button
presses with matching archived opportunities.
"""

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

import httpx

from .config import DATA_DIR, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from .notifier import (
    CATEGORY_GROUPS,
    GROUP_LABELS,
    TelegramNotifier,
    format_opportunity,
)
from .storage import Storage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("opportunity_bot")

STATE_FILE = DATA_DIR / "telegram_state.json"
MAX_RESULTS_PER_PRESS = 5
API = "https://api.telegram.org"


def _keyboard() -> dict:
    return {
        "inline_keyboard": [[
            {"text": "🎓 Scholarships", "callback_data": "cat:scholarships"},
            {"text": "🌍 Jobs", "callback_data": "cat:jobs"},
            {"text": "💻 Internships", "callback_data": "cat:internships"},
        ]]
    }


def _feedback_keyboard(storage: Storage, opp) -> dict:
    key = storage.feedback_key(opp.direct_url)
    return {"inline_keyboard": [[
        {"text": "👍 Like", "callback_data": f"fb:like:{key}"},
        {"text": "👎 Dislike", "callback_data": f"fb:dislike:{key}"},
    ]]}


def _load_offset() -> int:
    try:
        return int(json.loads(STATE_FILE.read_text(encoding="utf-8")).get("offset", 0))
    except Exception:
        return 0


def _save_offset(offset: int) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps({"offset": offset}), encoding="utf-8")


async def _api(client: httpx.AsyncClient, method: str, **payload) -> dict:
    url = f"{API}/bot{TELEGRAM_BOT_TOKEN}/{method}"
    resp = await client.post(url, json=payload, timeout=30.0)
    data = resp.json()
    if not data.get("ok"):
        logger.warning("Telegram %s failed: %s", method, str(data)[:300])
    return data


async def _send(client: httpx.AsyncClient, chat_id, text: str,
                reply_markup: dict | None = None) -> None:
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    await _api(client, "sendMessage", **payload)


async def _handle_feedback(client: httpx.AsyncClient, cb: dict,
                           storage: Storage) -> None:
    """Handle 👍/👎 button presses on individual opportunity cards."""
    cb_id = cb.get("id")
    data = cb.get("data", "")
    chat_id = (cb.get("message") or {}).get("chat", {}).get("id")
    msg_id = (cb.get("message") or {}).get("message_id")
    parts = data.split(":")
    vote, key = parts[1] if len(parts) > 1 else "", parts[2] if len(parts) > 2 else ""

    opp = next(
        (o for o in storage.load_matches()
         if storage.feedback_key(o.direct_url) == key),
        None,
    )
    if opp is None:
        await _api(client, "answerCallbackQuery", callback_query_id=cb_id,
                   text="Opportunity no longer in the archive.")
        return

    storage.record_feedback(opp.direct_url, vote, opp.title)
    if vote == "dislike":
        note = ("👎 Noted — I won't show you this one again for ~6 months.")
    else:
        note = "👍 Noted — I'll prioritize opportunities like this."
    await _api(client, "answerCallbackQuery", callback_query_id=cb_id,
               text=note[:200])
    # strip the buttons from the card so it can't be re-voted accidentally
    if chat_id and msg_id:
        await _api(client, "editMessageReplyMarkup", chat_id=chat_id,
                   message_id=msg_id, reply_markup={"inline_keyboard": []})


async def _handle_callback(client: httpx.AsyncClient, cb: dict,
                           storage: Storage) -> None:
    cb_id = cb.get("id")
    data = cb.get("data", "")
    chat_id = (cb.get("message") or {}).get("chat", {}).get("id")
    if data.startswith("fb:"):
        await _handle_feedback(client, cb, storage)
        return
    await _api(client, "answerCallbackQuery", callback_query_id=cb_id,
               text="Fetching matches…")
    if not chat_id or not data.startswith("cat:"):
        return

    group = data.split(":")[1]
    parts = data.split(":")
    page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
    cats = CATEGORY_GROUPS.get(group, set())
    matches = [o for o in storage.load_matches()
               if o.category in cats and not storage.is_disliked(o.direct_url)]
    # liked items pinned to the top, then by match score
    matches.sort(key=lambda o: (storage.is_liked(o.direct_url), o.match_score),
                 reverse=True)

    emoji, label = GROUP_LABELS.get(group, ("✨", "RESULTS"))
    if not matches:
        await _send(client, chat_id,
                    f"{emoji} <b>{label}</b>\n\nNo matches yet — the agent hunts "
                    "every 6 hours. Check back soon!",
                    reply_markup=_keyboard())
        return

    per_page = MAX_RESULTS_PER_PRESS
    total_pages = max(1, -(-len(matches) // per_page))  # ceil div
    page = max(1, min(page, total_pages))
    page_items = matches[(page - 1) * per_page: page * per_page]

    header = (f"{emoji} <b>{label}</b> — {len(matches)} match(es) found\n"
              f"Page {page}/{total_pages} (sorted by match score)")
    await _send(client, chat_id, header)
    for opp in page_items:
        await _send(client, chat_id, format_opportunity(opp),
                    reply_markup=_feedback_keyboard(storage, opp))
        await asyncio.sleep(1.0)

    nav = []
    if page > 1:
        nav.append({"text": "⬅️ Prev", "callback_data": f"cat:{group}:{page - 1}"})
    if page < total_pages:
        nav.append({"text": "➡️ Next", "callback_data": f"cat:{group}:{page + 1}"})
    kb = {"inline_keyboard": []}
    if nav:
        kb["inline_keyboard"].append(nav)
    kb["inline_keyboard"].append([
        {"text": "🎓 Scholarships", "callback_data": "cat:scholarships"},
        {"text": "🌍 Jobs", "callback_data": "cat:jobs"},
        {"text": "💻 Internships", "callback_data": "cat:internships"},
    ])
    await _send(client, chat_id,
                f"Page {page}/{total_pages} — {len(matches) - page * per_page if page < total_pages else 0} more in later pages."
                if page < total_pages else
                f"End of results — {len(matches)} total {label.lower()}.",
                reply_markup=kb)


async def _handle_message(client: httpx.AsyncClient, msg: dict) -> None:
    chat_id = (msg.get("chat") or {}).get("id")
    if not chat_id:
        return
    await _send(
        client, chat_id,
        "🤖 <b>Opportunity Hunter</b>\n\n"
        "I hunt scholarships, paid internships, and remote jobs 24/7.\n"
        "Press a button below to see your matches:\n\n"
        "• 🎓 <b>Scholarships</b> — Bachelor's & Master's funding, grants, "
        "financial aid & special awards\n"
        "• 🌍 <b>Jobs</b> — paid remote roles\n"
        "• 💻 <b>Internships</b> — paid internships & fellowships",
        reply_markup=_keyboard(),
    )


async def poll_once() -> int:
    """Fetch pending updates, handle them, persist offset. Returns #handled."""
    if not TELEGRAM_BOT_TOKEN:
        logger.error("TELEGRAM_BOT_TOKEN not set.")
        return 0
    offset = _load_offset()
    handled = 0
    async with httpx.AsyncClient(timeout=40.0) as client:
        resp = await client.get(
            f"{API}/bot{TELEGRAM_BOT_TOKEN}/getUpdates",
            params={"offset": offset, "timeout": 0, "allowed_updates":
                    json.dumps(["message", "callback_query"])},
        )
        data = resp.json()
        if not data.get("ok"):
            logger.warning("getUpdates failed: %s", str(data)[:300])
            return 0
        updates = data.get("result", [])
        storage = Storage()
        for upd in updates:
            uid = upd.get("update_id")
            if uid is not None:
                offset = max(offset, uid + 1)
            if "callback_query" in upd:
                await _handle_callback(client, upd["callback_query"], storage)
                handled += 1
            elif "message" in upd:
                await _handle_message(client, upd["message"])
                handled += 1
            await asyncio.sleep(0.3)
    _save_offset(offset)
    return handled


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="Opportunity Hunter Telegram bot")
    parser.add_argument("--once", action="store_true",
                        help="Poll once and exit (used by scheduled workflow)")
    parser.add_argument("--loop", type=int, default=0,
                        help="Poll continuously every N seconds (local dev)")
    args = parser.parse_args()

    if args.loop > 0:
        async def _loop():
            while True:
                try:
                    n = await poll_once()
                    if n:
                        logger.info("handled %d update(s)", n)
                except Exception as exc:
                    logger.error("poll error: %s", exc)
                await asyncio.sleep(args.loop)
        asyncio.run(_loop())
    else:
        n = asyncio.run(poll_once())
        logger.info("done, handled %d update(s)", n)


if __name__ == "__main__":
    main()
