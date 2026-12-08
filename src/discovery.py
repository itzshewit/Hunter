"""Anti-bias discovery matrix: rotates 6 search mechanisms across runs.

Implements the orchestrator directive — never settle for famous flagship
programs. Each hunt run consumes the next slice of a deterministic query
pool covering all six mechanisms; the offset persists in
data/discovery_state.json so queries are never repeated within a cycle.
"""

import json
import logging
from pathlib import Path

from .config import DATA_DIR

logger = logging.getLogger(__name__)

STATE_PATH = DATA_DIR / "discovery_state.json"
QUERIES_PER_RUN = 6

# ---- Mechanism pools ----

# M1: TLD & geographic dorking
TLD_DOMAINS = [
    "site:.edu", "site:.ca", "site:.ac.uk", "site:.ie",
    "site:.de", "site:.nl", "site:.se", "site:.no", "site:.fi",
    "site:.jp", "site:.kr", "site:.au", "site:.nz", "site:.in",
    "site:.ae", "site:.za",
]
TLD_TRACK = '("full tuition" OR "100% tuition" OR "stipend") ("international students" OR "developing countries")'

# M2: financial-aid terminology harvesting
M2_FORMULAS = [
    '("demonstrated financial need" AND "academic merit") ("renewable for up to four years" OR "satisfactory academic progress") "international"',
    '("tuition waiver" AND "living allowance") ("master\'s" OR "graduate") ("non-EU" OR "international")',
    '("need-blind" OR "meets 100% of demonstrated need") "international applicants"',
]

# M3: departmental / faculty / lab-funded fellowships
M3_FORMULAS = [
    '("fully funded" OR "fellowship" OR "assistantship") ("MSc" OR "Master\'s") ("Computer Science" OR "Engineering" OR "Economics") -PhD',
    '("summer research program" OR "visiting student researcher") ("travel grant" OR "accommodation" OR "stipend") ("undergraduate" OR "master\'s")',
]

# M4: ATS x-raying (Greenhouse / Lever / Ashby)
ATS_SITES = "site:boards.greenhouse.io OR site:jobs.lever.co OR site:ashbyhq.com"
M4_FORMULAS = [
    f'{ATS_SITES} ("work from anywhere" OR "globally remote" OR "remote - worldwide" OR "location independent") ("engineer" OR "analyst" OR "intern")',
    f'{ATS_SITES} ("visa sponsorship" AND ("relocation package" OR "relocation assistance")) ("graduate" OR "junior" OR "intern" OR "new grad")',
]

# M5: bilateral diplomatic & development agencies (beyond the Big 5)
M5_AGENCIES = [
    "KOICA South Korea scholarship", "JICA Japan scholarship",
    "TaiwanICDF scholarship", "SINGA Singapore scholarship",
    "VLIR-UOS Belgium scholarship", "Orange Knowledge Netherlands scholarship",
    "Swiss Government Excellence scholarship", "Romanian MFA scholarship",
    "Polish NAWA scholarship", "Slovak National Scholarship",
    "AMEXCID Mexico scholarship", "AGCID Chile scholarship",
    "Islamic Development Bank IsDB scholarship", "OPEC Fund OFID scholarship",
    "African Development Bank scholarship", "Aga Khan Foundation scholarship",
    "Indian Council for Cultural Relations ICCR", "MEXT Japan scholarship",
]

# M6: emerging open-source / fellowship / async talent ecosystems
M6_FORMULAS = [
    '("paid remote internship" OR "remote fellowship") "stipend" ("worldwide" OR "international") -unpaid',
    '("graduate rotational program" OR "young professionals") "visa sponsorship"',
]

CYCLES = ['"2027/2028"', '"2027-2028"', '"2028/2029"', '"Summer 2027"', '"Fall 2027"']


def _cartesian(first: list[str], second: list[str], template: str) -> list[str]:
    return [template.format(a=a, b=b) for a in first for b in second]


def build_query_pool() -> list[dict]:
    """Build the full (mechanism, query) pool, mechanisms interleaved."""
    pools: list[list[dict]] = []

    # M1: each TLD domain x each cycle
    m1 = [
        {"mechanism": "M1 TLD Dork", "query": f"{d} {TLD_TRACK} {c}"}
        for d in TLD_DOMAINS for c in CYCLES
    ]
    pools.append(m1)

    # M2/M3/M6: formulas x cycles
    for label, formulas in (
        ("M2 Aid Terminology", M2_FORMULAS),
        ("M3 Dept Fellowships", M3_FORMULAS),
        ("M6 Async Ecosystems", M6_FORMULAS),
    ):
        pools.append([
            {"mechanism": label, "query": f"{f} {c}"}
            for f in formulas for c in CYCLES
        ])

    # M4: ATS formulas x cycles
    pools.append([
        {"mechanism": "M4 ATS X-Ray", "query": f"{f} {c}"}
        for f in M4_FORMULAS for c in CYCLES
    ])

    # M5: agencies x cycles (cap at 2 cycles per agency to keep pool sane)
    pools.append([
        {"mechanism": "M5 Bilateral Agency",
         "query": f'"{a}" scholarship ("2027/2028" OR "2028/2029") ("master\'s" OR "bachelor\'s") application open'}
        for a in M5_AGENCIES
    ])

    # Round-robin interleave so consecutive runs touch every mechanism
    interleaved: list[dict] = []
    idx = 0
    while any(idx < len(p) for p in pools):
        for p in pools:
            if idx < len(p):
                interleaved.append(p[idx])
        idx += 1
    return interleaved


class DiscoveryEngine:
    """Hands out the next batch of discovery queries each run."""

    def __init__(self, state_path: Path = STATE_PATH,
                 per_run: int = QUERIES_PER_RUN):
        self.state_path = state_path
        self.per_run = per_run
        self._offset = self._load()

    def _load(self) -> int:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return int(data.get("offset", 0))
        except (OSError, json.JSONDecodeError, ValueError):
            return 0

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"offset": self._offset}), encoding="utf-8")
        tmp.replace(self.state_path)

    def next_batch(self) -> list[dict]:
        pool = build_query_pool()
        if not pool:
            return []
        batch = []
        for i in range(self.per_run):
            batch.append(pool[(self._offset + i) % len(pool)])
        self._offset = (self._offset + self.per_run) % len(pool)
        self._save()
        logger.info("Discovery rotation: offset now %d (pool %d)",
                    self._offset, len(pool))
        return batch
