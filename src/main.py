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
    stats.duplicates_skipped = dupes
    logger.info("After dedup: %d new, %d duplicates", len(new_items), dupes)

    # ---- 3. Deterministic pre-filter (zero tokens) ----
    candidates, rejected = filter_items(new_items)
    stats.rejected = rejected
    # Spend the limited LLM budget on scholarships/funding first
    candidates.sort(key=_priority, reverse=True)
    stats.prefetched_passed = len(candidates)
    logger.info("Prefilter: %d passed, %d rejected", len(candidates), rejected)

    # ---- 4. LLM evaluation (capped) ----
    matched = []
    llm_budget = max_llm_calls
    for item in candidates:
        if llm_budget <= 0:
            logger.info("LLM call budget exhausted (%d); stopping evaluation.",
                        max_llm_calls)
            break
        try:
            page_text = await enrich_with_page_text(item)
            result = await evaluator.evaluate(item, page_text)
            stats.llm_evaluated += 1
            llm_budget -= 1
            if result is not None:
                result.discovery_mechanism = getattr(item, "mechanism", "") or ""
        except Exception as exc:
            stats.llm_errors += 1
            logger.error("evaluation failed for %s: %s", item.url, exc)
            continue

        if result is None:
            stats.llm_errors += 1
            continue

        # Mark seen regardless of match so we don't re-evaluate forever
        if not dry_run:
            storage.mark_seen(item.url, {"title": item.title})

        if not result.is_relevant or result.match_score < MATCH_SCORE_CUTOFF:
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
            await notifier.send(format_opportunity(opp))
        await notifier.send(format_run_summary(stats, matched))
    elif notify_empty:
        await notifier.send(format_run_summary(stats, []))

    return stats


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
