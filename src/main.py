"""CLI entrypoint & async orchestration pipeline for the Opportunity Hunter."""

import argparse
import asyncio
import logging
import sys
from datetime import datetime, timezone

from .config import DEFAULT_MAX_LLM_CALLS, MATCH_SCORE_CUTOFF

# Priority tiers for LLM evaluation order: scholarships/funding first,
# then internships/fellowships, then jobs — so limited free-tier quota is
# spent on the candidate's highest-value categories first.
_PRIORITY_EDU = ("scholarship", "financial aid", "funding", "grant", "bursary",
                 "award", "fellowship", "assistantship", "fully funded",
                 "master", "bachelor", "undergraduate", "gsoc", "outreachy")
_PRIORITY_INTERN = ("intern", "junior", "entry", "trainee")


def _priority(item) -> int:
    text = f"{item.title} {item.organization} {item.description} {item.category_hint}".lower()
    if any(k in text for k in _PRIORITY_EDU):
        return 2
    if any(k in text for k in _PRIORITY_INTERN):
        return 1
    return 0


BATCH_SIZE = 5
# Stratified LLM budget: scholarships/funding get the largest share but
# internships and jobs always get evaluated too — no category can starve.
_TIER_QUOTAS = {2: 0.50, 1: 0.30, 0: 0.20}


def _interleave_by_source(items: list) -> list:
    """Round-robin items across fetch sources so one giant feed can't
    dominate a tier's evaluation budget."""
    by_source: dict[str, list] = {}
    for it in items:
        by_source.setdefault(getattr(it, "source", "") or "?", []).append(it)
    out = []
    while any(by_source.values()):
        for src in list(by_source):
            if by_source[src]:
                out.append(by_source[src].pop(0))
    return out


def _select_diverse(candidates: list, budget: int) -> list:
    """Pick `budget` candidates with per-tier quotas and per-source
    diversification, preserving priority order inside each tier."""
    tiers: dict[int, list] = {2: [], 1: [], 0: []}
    for it in candidates:
        tiers[_priority(it)].append(it)
    selected: list = []
    for tier in (2, 1, 0):
        quota = int(budget * _TIER_QUOTAS[tier])
        selected.extend(_interleave_by_source(tiers[tier])[:quota])
    if len(selected) < budget:
        chosen = {id(i) for i in selected}
        rest = [i for i in candidates if id(i) not in chosen]
        selected.extend(rest[: budget - len(selected)])
    return selected[:budget]
from .discovery import DiscoveryEngine
from .fetchers.ddg_fetcher import DdgFetcher
from .fetchers.github_fetcher import GithubFetcher
from .fetchers.github_search_fetcher import GithubSearchFetcher
from .fetchers.institution_fetcher import InstitutionFetcher
from .fetchers.rss_fetcher import RssFetcher
from .fetchers.seed_fetcher import SeedFetcher
from .fetchers.web_scraper import WebScraper
from .llm_evaluator import LlmEvaluator, MockEvaluator, enrich_with_page_text
from .models import RunStats
from .notifier import TelegramNotifier, format_opportunity, format_run_summary
from .prefilter import filter_items
from .storage import Storage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("opportunity_hunter")


async def run_hunt(dry_run: bool = False, max_llm_calls: int = DEFAULT_MAX_LLM_CALLS,
                   notify_empty: bool = False, source: str | None = None) -> RunStats:
    stats = RunStats()
    storage = Storage()
    evaluator = LlmEvaluator()
    if dry_run and not evaluator.gemini_key and not evaluator.groq_key:
        logger.info("No LLM API keys configured; using MockEvaluator for dry-run.")
        evaluator = MockEvaluator()
    notifier = TelegramNotifier()

    # ---- 1. Fetch ----
    fetchers = _build_fetchers(source)
    if source is None:
        # Anti-bias discovery matrix: rotated DDG dork queries each run
        batch = DiscoveryEngine().next_batch()
        if batch:
            fetchers.append(DdgFetcher(batch))
    raw_items = []
    for fetcher in fetchers:
        try:
            items = await fetcher.fetch()
            raw_items.extend(items)
            logger.info("[%s] fetched %d items", fetcher.name, len(items))
        except Exception as exc:
            logger.error("fetcher %s crashed: %s", fetcher.name, exc)
        finally:
            await fetcher.aclose()
    stats.fetched = len(raw_items)

    # ---- 2. Deduplicate against persistent storage ----
    new_items, dupes = storage.filter_new(raw_items)
    # Hard suppression: disliked URLs are never re-evaluated or re-shown
    # for ~6 months (saves LLM quota too).
    before_fb = len(new_items)
    new_items = [i for i in new_items if not storage.is_disliked(i.url)]
    fb_suppressed = before_fb - len(new_items)
    stats.duplicates_skipped = dupes + fb_suppressed
    logger.info("After dedup: %d new, %d duplicates, %d disliked-suppressed",
                len(new_items), dupes, fb_suppressed)

    # ---- 3. Deterministic pre-filter (zero tokens) ----
    candidates, rejected = filter_items(new_items)
    stats.rejected = rejected
    stats.prefetched_passed = len(candidates)
    logger.info("Prefilter: %d passed, %d rejected", len(candidates), rejected)

    # ---- 4. Batched LLM evaluation (capped, stratified across tiers) ----
    matched = []
    eval_queue = _select_diverse(candidates, max_llm_calls)
    for start in range(0, len(eval_queue), BATCH_SIZE):
        chunk = eval_queue[start:start + BATCH_SIZE]
        try:
            texts = await asyncio.gather(
                *(enrich_with_page_text(it) for it in chunk))
            results = await evaluator.evaluate_batch(list(zip(chunk, texts)))
        except Exception as exc:
            stats.llm_errors += len(chunk)
            logger.error("batch evaluation failed: %s", exc)
            continue
        for item, result in zip(chunk, results):
            if result is None:
                stats.llm_errors += 1
                continue
            stats.llm_evaluated += 1
            result.discovery_mechanism = getattr(item, "mechanism", "") or ""
            # Mark seen regardless of match so we don't re-evaluate forever
            if not dry_run:
                storage.mark_seen(item.url, {"title": item.title})
            if not result.is_relevant or result.match_score < MATCH_SCORE_CUTOFF:
                continue
            if storage.is_disliked(result.direct_url):
                continue
            matched.append(result)
            if not dry_run:
                storage.record_match(result)

    stats.new_matched = len(matched)
    stats.finished_at = datetime.now(timezone.utc)

    # ---- 5. Output / notify ----
    if dry_run:
        _print_dry_run(matched, stats)
    elif matched:
        for opp in matched:
            await notifier.send(
                format_opportunity(opp),
                reply_markup=_feedback_keyboard(storage, opp))
        await notifier.send(format_run_summary(stats, matched))
    elif notify_empty:
        await notifier.send(format_run_summary(stats, []))

    return stats


def _feedback_keyboard(storage: Storage, opp) -> dict:
    key = storage.feedback_key(opp.direct_url)
    return {"inline_keyboard": [[
        {"text": "👍 Like", "callback_data": f"fb:like:{key}"},
        {"text": "👎 Dislike", "callback_data": f"fb:dislike:{key}"},
    ]]}


def _build_fetchers(source: str | None):
    if source == "rss":
        return [RssFetcher()]
    if source == "github":
        return [GithubFetcher(), GithubSearchFetcher()]
    if source == "web":
        return [WebScraper()]
    if source == "institutions":
        return [InstitutionFetcher()]
    if source == "seeds":
        return [SeedFetcher()]
    if source == "ddg":
        return [DdgFetcher(DiscoveryEngine().next_batch())]
    return [SeedFetcher(), RssFetcher(), GithubFetcher(), GithubSearchFetcher(),
            InstitutionFetcher(), WebScraper()]


def _print_dry_run(matched, stats: RunStats) -> None:
    print("\n" + "=" * 60)
    print("DRY RUN — no storage mutation, no Telegram messages")
    print("=" * 60)
    print(f"Fetched: {stats.fetched} | Dedup-new: {stats.prefetched_passed + stats.duplicates_skipped}")
    print(f"Prefilter passed: {stats.prefetched_passed} | Rejected: {stats.rejected}")
    print(f"LLM evaluated: {stats.llm_evaluated} | Matched (score>={MATCH_SCORE_CUTOFF}): {stats.new_matched}")
    print(f"Duplicates skipped: {stats.duplicates_skipped} | LLM errors: {stats.llm_errors}")
    print("-" * 60)
    if not matched:
        print("No matching opportunities this run.")
        return
    from .notifier import format_opportunity
    for opp in matched:
        # strip HTML tags for readable stdout
        import re
        text = re.sub(r"<[^>]+>", "", format_opportunity(opp))
        print("\n" + text)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="AI Opportunity Hunting Agent")
    parser.add_argument("--dry-run", action="store_true",
                        help="Evaluate up to a few items, print to stdout, no persistence/notify")
    parser.add_argument("--max-llm-calls", type=int, default=DEFAULT_MAX_LLM_CALLS,
                        help="Cap LLM calls per run (default 35)")
    parser.add_argument("--notify-empty", action="store_true",
                        help="Send Telegram summary even when 0 new matches")
    parser.add_argument("--source",
                        choices=["rss", "github", "web", "institutions", "seeds", "ddg"],
                        default=None, help="Run only one fetcher source")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    stats = asyncio.run(run_hunt(
        dry_run=args.dry_run,
        max_llm_calls=args.max_llm_calls,
        notify_empty=args.notify_empty,
        source=args.source,
    ))
    logger.info("Run complete: %s", stats.model_dump())
    sys.exit(0)


if __name__ == "__main__":
    main()
