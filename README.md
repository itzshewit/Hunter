# Opportunity Hunter Agent

A **$0.00/month** autonomous AI agent that hunts the web every 6 hours for:

- 🎓 **Fully funded** BSc-transfer & MSc scholarships (CS / SE / AI / ECE)
- 💻 **Paid remote internships** (incl. fellowships like GSoC, Outreachy, MLH)
- 🌍 **Paid remote junior / entry-level / trainee** jobs in SWE, Android, AI/ML

For every high-match discovery it deduplicates against committed repo storage,
evaluates eligibility with **Gemini 2.5 Flash** (free tier, structured outputs)
with a **Groq** fallback, drafts tailored pitches for top matches, and pushes
formatted alerts to **Telegram**.

Runs on **GitHub Actions** (`cron: every 6 hours`) — no servers, no paid APIs.

---

## Architecture

```
fetchers (RSS/JSON feeds · GitHub README tables · portal scraper)
   → dedup vs data/seen_opportunities.json  (URL canonicalization)
   → deterministic keyword prefilter        (zero tokens spent)
   → fetch full page text (≤7000 chars)
   → Gemini 2.5 Flash structured output     (Groq fallback on 429/503)
   → match_score ≥ 75 ?
   → Telegram HTML alert (+ pitch draft if score ≥ 85)
   → archive CSV + commit data/ back to repo
```

| File | Purpose |
|---|---|
| `src/config.py` | Settings, env vars, **candidate profile**, keyword filters, source registry |
| `src/models.py` | Pydantic v2 schemas (`RawOpportunity`, `EvaluatedOpportunity`, `RunStats`) |
| `src/utils.py` | URL canonicalizer (strips UTM/tracking params), HTML→text, async rate limiter |
| `src/storage.py` | Thread-safe JSON dedup store + append-only CSV archive |
| `src/prefilter.py` | Hard-reject & domain keyword gate (no LLM tokens wasted) |
| `src/fetchers/` | `rss_fetcher.py`, `github_fetcher.py`, `web_scraper.py` (all extend `BaseFetcher`, 20s timeout) |
| `src/llm_evaluator.py` | Gemini `response_schema` structured output + Groq `llama-3.3-70b-versatile` fallback; 4.5s pacing |
| `src/notifier.py` | Telegram Bot API HTML formatter, escaping, ≤4000-char chunking, retry |
| `src/main.py` | CLI (`--dry-run`, `--max-llm-calls`, `--notify-empty`, `--source`) + orchestrator |

---

## 1. Get a free Gemini API key

1. Go to **https://aistudio.google.com/apikey** and sign in with a Google account.
2. Click **Create API key** → copy it.
3. Free tier includes `gemini-2.5-flash` — no billing required.

## 2. Get a free Groq API key (fallback)

1. Go to **https://console.groq.com/keys** and sign up (free).
2. Click **Create API Key** → copy it.
3. The agent uses `llama-3.3-70b-versatile` via Groq's OpenAI-compatible endpoint, only when Gemini returns 429/503.

## 3. Create a Telegram bot & get your Chat ID

1. In Telegram, message **@BotFather** → `/newbot` → follow prompts → copy the **bot token**.
2. Message your new bot anything (e.g. "hi"), then open:
   `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates`
   and find `"chat":{"id": <NUMBER>}` — that's your `TELEGRAM_CHAT_ID`.
   (For groups, use the negative group id.)

## 4. Configure secrets in GitHub

1. Push this repo to GitHub.
2. **Settings → Secrets and variables → Actions → New repository secret** — add:
   - `GEMINI_API_KEY`
   - `GROQ_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
3. **Actions → Opportunity Hunter → Run workflow** (optionally tick *dry run*).

## 5. Local usage

```bash
pip install -r requirements.txt
cp .env.example .env   # fill in keys

# Full dry run against live sources (uses mock LLM if no keys):
python -m src.main --dry-run --max-llm-calls 5

# Real run:
python -m src.main
```

### CLI flags

| Flag | Effect |
|---|---|
| `--dry-run` | Fetch + evaluate, print to stdout; **no** storage writes, **no** Telegram |
| `--max-llm-calls N` | Cap LLM calls per run (default 35) to protect free quotas |
| `--notify-empty` | Send a run summary to Telegram even with 0 matches |
| `--source {rss,github,web}` | Run only one fetcher |
| `--verbose` | DEBUG logging |

## 6. Tests

```bash
python -m pytest -q
```

Covers URL canonicalization/dedup persistence, prefilter rules, RSS/JSON &
Markdown-table parsing, Gemini→Groq 429 fallback, and Telegram escaping/chunking.

## Hunting methods (beyond mainstream sources)

The agent uses several overlapping methods so niche opportunities aren't missed:

1. **Classic feeds** — WeWorkRemotely, Remotive, Jobicy, RemoteOK, Himalayas +
   scholarship blogs (Scholars4Dev, Opportunity Desk, AfterSchoolAfrica,
   ScholarshipPositions, ScholarshipOffice, MPoweredMe, StudyAbroadShots).
2. **Curated GitHub lists** — README tables *and* bullet lists from known
   internship/fellowship repos.
3. **Dynamic GitHub discovery** (`github_search_fetcher.py`) — queries GitHub's
   repo search API for community-maintained scholarship/internship lists
   ("scholarships list", "fully funded scholarships", "master scholarships", …)
   so newly published lists are found automatically.
4. **Portal scraping** — GSoC, Outreachy, DAAD, Erasmus Mundus catalogue,
   Commonwealth Scholarships, scholarship aggregators (Playwright fallback for
   JS-only pages).
5. **Schema.org JSON-LD** — parses structured `Scholarship`/`JobPosting` data
   embedded in pages, both on portal listings and on every detail page before
   LLM evaluation — catches awards that never appear in feeds.

## Interactive Telegram bot

The bot (`src/bot.py`) runs via a second workflow (`bot-poll.yml`) that polls
`getUpdates` every 5 minutes — GitHub Actions can't host a persistent listener,
so each run answers pending button presses and persists the update offset in
`data/telegram_state.json` (auto-committed back).

- `/start` (or any message) → menu with 3 inline buttons
- **🎓 Scholarships** → BSc & MSc scholarships, grants, financial aid, special/limited awards
- **🌍 Jobs** → paid remote roles
- **💻 Internships** → paid internships & open-source fellowships

Each result includes funding/pay, deadline, eligibility, **"what they're
looking for"** research, key requirements, apply link, and a copy-paste pitch
draft for top matches (score ≥ 85).

Local dev: `python -m src.bot --loop 5` polls continuously every 5 s.

## Notes & tuning

- **Rate limits:** Gemini free tier ≈ 10–15 RPM; the agent paces LLM calls at
  4.5 s intervals and caps at 35 calls/run. On 429/503 it falls back to Groq.
- **Deduplication:** URLs are canonicalized (UTM/tracking params stripped,
  trailing slashes removed) before lookup in `data/seen_opportunities.json`.
- **Playwright:** disabled by default (`ENABLE_PLAYWRIGHT=false`); the GitHub
  Action installs Chromium and enables it for JS-only pages.
- **Cost:** $0.00/month — all APIs used are free tiers; persistence is plain
  JSON/CSV committed by the Actions runner.
