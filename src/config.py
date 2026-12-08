"""Central configuration: settings, env vars, candidate profile, filters, sources."""

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
SEEN_JSON = DATA_DIR / "seen_opportunities.json"
ARCHIVE_CSV = DATA_DIR / "opportunities_archive.csv"
FEEDBACK_JSON = DATA_DIR / "feedback.json"
DISLIKE_SUPPRESS_DAYS = 183  # ~6 months

load_dotenv(BASE_DIR / ".env")

# ---- Environment / secrets ----
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
ENABLE_PLAYWRIGHT = os.getenv("ENABLE_PLAYWRIGHT", "false").lower() == "true"

# ---- LLM tuning ----
# Env-overridable; ordered fallback candidates are tried on 404 (model retired)
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_MODEL_FALLBACKS = [
    "gemini-2.5-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-2.0-flash",
    "gemini-flash-latest",
]
GEMINI_LITE_MODEL = os.getenv("GEMINI_LITE_MODEL", "gemini-2.5-flash-lite")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
LLM_TEMPERATURE = 0.1
MAX_ARTICLE_CHARS = 7000
MATCH_SCORE_CUTOFF = 75
DRAFT_SCORE_THRESHOLD = 85
DEFAULT_MAX_LLM_CALLS = 100  # items evaluated per run (batched ~5/call)
LLM_PACING_SECONDS = 4.5  # ~13 RPM ceiling for Gemini free tier
HTTP_TIMEOUT_SECONDS = 20.0
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 OpportunityHunter/1.0"
)

# ---- Candidate profile (embedded for the LLM system prompt) ----
CANDIDATE_PROFILE = """
Name: Shewit Gebrehiwot Gebreegziabher
Nationality/Location: Ethiopian citizen based in Addis Ababa, Ethiopia.
Requires visa sponsorship / full international funding for on-campus degrees.
Eligible for global remote roles and international / Sub-Saharan African scholarships.

Availability: Immediately available for remote internships, trainee roles, and jobs.
Targeting 2027 and 2028 entry terms for BSc transfer and MSc programs.

Education:
- Pursuing accelerated B.S. in Computer Science at University of the People
  (started June 2025, expected graduation August 2027).
- High school: residential boarding school graduate; scored 653/700 on the
  Ethiopian Grade 12 National Examination.
- English: TOEFL iBT 97 (April 2025).

Technical stack & experience:
- Mobile & frontend: Android app development (Kotlin, Android Studio, Capacitor),
  React, TypeScript, Vite, offline-first mobile architecture.
- Backend & cloud: Supabase (PostgreSQL), Firebase Auth, Cloud Firestore,
  REST APIs, Python, Machine Learning.
- Founder & CEO of Luwa Academy (2025-present): EdTech startup building
  offline-first Android learning apps (Luwa Academy, Luwa English) serving
  Ethiopian students; engineered content pipelines with 8,000+ solved national
  exam and English questions; managed Google Play Console closed beta testing
  and production compliance.
- AI/ML: Machine Learning Intern at Prodigy Infotech (July 2025); AI training,
  technical evaluation, and data labeling contributor (OpenTrain AI, AfterQuery,
  A.Team).
- Training: ALX Africa (AI Career Essentials, Professional Foundations),
  5 Million Ethiopian Coders (Udacity), Addis Ababa University ISHub Networking.

Honors & leadership:
- 1st Place, Second Ethiopian Mathematical Olympiad (2024); National Finalist,
  Mind Plus Maths.
- Founder of SAT prep YouTube channel (~12,000 subscribers).

High-interest target universities/programs (boost score +10 when matched):
Berea College, University of Waterloo, Memorial University of Newfoundland,
University of Nevada Reno, University of Guelph, TU Delft, Loyola Marymount
University, KAIST, NYU Abu Dhabi, Erasmus Mundus Joint Master Degrees, DAAD,
Mastercard Foundation Scholars Program, Google Summer of Code (GSoC),
Outreachy, MLH Fellowship.
"""

# ---- Deterministic pre-filter ----
HARD_REJECT_KEYWORDS = [
    "us citizens only", "u.s. citizens only", "u.s. citizenship required",
    "us citizenship required", "security clearance", "ts/sci", "top secret",
    "unpaid", "volunteer", "10+ years", "8+ years", "10+ yrs", "8+ yrs",
    "staff engineer", "principal engineer", "director of", "vp of",
    "vice president", "nursing", "accounting", "sales representative",
]

DOMAIN_KEYWORDS = [
    "scholarship", "fellowship", "fully funded", "stipend", "master",
    "undergraduate", "bachelor", "computer science", "software", "android",
    "kotlin", "react", "typescript", "python", "ai", "machine learning",
    "intern", "junior", "entry", "trainee", "developer", "engineer", "gsoc",
    "outreachy", "mobile", "backend", "frontend", "ml ", "data science",
    "financial aid", "funding", "grant", "bursary", "award", "tuition",
    "assistantship", "fund ",
]

# ---- Source registry ----
RSS_FEEDS = [
    # Jobs & internships
    "https://weworkremotely.com/categories/remote-programming-jobs.rss",
    "https://remotive.com/api/remote-jobs?category=software-dev&limit=50",
    "https://jobicy.com/api/v2/remote-jobs?count=50&tag=python",
    "https://jobicy.com/api/v2/remote-jobs?count=50&tag=android",
    "https://himalayas.app/jobs/api?limit=50",
    "https://remoteok.com/api",
    "https://www.arbeitnow.com/api/job-board-api",
    # Scholarships & fellowships
    "https://www.scholars4dev.com/feed/",
    "https://opportunitydesk.org/feed/",
    "https://www.afterschoolafrica.com/feed/",
    # Niche scholarship aggregators (often missed by mainstream sources)
    "https://www.scholarshippositions.com/feed/",
    "https://www.scholarshipoffice.com/feed/",
    "https://www.mpoweredme.com/feed/",
    "https://www.studyabroadshots.com/feed/",
]

GITHUB_RAW_REPOS = [
    "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/README.md",
    "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/README.md",
    "https://raw.githubusercontent.com/vanshb03/Summer2026-Internships/main/README.md",
    "https://raw.githubusercontent.com/pittcsc/Summer2026-Internships/main/README.md",
    "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/README.md",
    "https://raw.githubusercontent.com/zapplyjobs/Internships-2027/main/README.md",
    "https://raw.githubusercontent.com/zapplyjobs/Internships-2028/main/README.md",
    "https://raw.githubusercontent.com/SimplifyJobs/Summer2028-Internships/dev/README.md",
]

# Fellowship / scholarship portals scraped for listing links
PORTAL_URLS = [
    "https://summerofcode.withgoogle.com/",
    "https://www.outreachy.org/",
    "https://www.daad.de/en/studying-in-germany/scholarships/",
    "https://www.mastersportal.com/scholarships",
    "https://www.opportunitydesk.org/",
    "https://www.scholarshippositions.com/",
    "https://www.scholarshipportal.com/scholarships",
    "https://www.scholarshipoffice.com/",
    "https://www.eacea.ec.europa.eu/scholarships/erasmus-mundus-catalogue_en",
    "https://www.mpoweredme.com/",
    "https://www.studyabroadshots.com/",
    "https://www.commonwealthscholarships.org/",
    "https://www.internationalscholarships.com/",
    # Remote-first / visa-sponsorship job boards (career module)
    "https://himalayas.app/jobs",
    "https://www.workingnomads.com/",
    "https://www.remoterocketship.com/",
]

# Official institutional scholarship / financial-aid pages.
# These are the *primary sources* — generous funders (need-blind/need-aware
# universities, trustee awards, government scholarships) publish real
# eligibility fine print here that aggregators never pick up.
INSTITUTION_SEED_URLS = [
    # Need-blind / extremely generous US universities (meet full need incl. internationals)
    "https://financialaid.harvard.edu/",
    "https://finaid.yale.edu/",
    "https://finaid.princeton.edu/",
    "https://sfs.mit.edu/",
    "https://www.dartmouth.edu/financial-aid/",
    "https://www.berea.edu/fullyfunded",
    "https://www.berea.edu/admissions-aid",
    # Target universities from candidate profile
    "https://uwaterloo.ca/future-students/financial-aid-scholarships",
    "https://www.mun.ca/admissions/awards-scholarships/",
    "https://www.unr.edu/admissions/financial-aid/scholarships",
    "https://www.uoguelph.ca/future-student/financial-aid-awards",
    "https://www.tudelft.nl/en/education/scholarships",
    "https://www.lmu.edu/admission/financialaid/",
    "https://www.kaist.ac.kr/en/html/admission/02_02_01.php",
    "https://nyuad.nyu.edu/en/student-life/financial-aid.html",
    # Other generous institutional funders
    "https://www.northcentralcollege.edu/admissions-aid/financial-aid",
    "https://www.amherst.edu/offices/financialaid",
    "https://www.bowdoin.edu/financial-aid/",
    "https://www.davidson.edu/admission-aid/financial-aid",
    "https://www.fulbright.fi/",
    "https://www.schwarzman.com/scholars/",
    # Additional need-aware / generous institutions
    "https://www.williams.edu/admission/financial-aid/",
    "https://www.swarthmore.edu/financial-aid",
    "https://www.haverford.edu/financial-aid",
    "https://www.trinity.edu/admission/financial-aid",
    "https://www.vanderbilt.edu/financial-aid/",
    "https://www.colorado.edu/admissions/financial-aid",
    "https://www.arizona.edu/admissions/cost-and-aid/scholarships",
    "https://www.wisc.edu/cost/financial-aid/scholarships/",
    "https://www.umn.edu/admissions/financial-aid/scholarships",
    "https://www.emory.edu/about/policies/financial-aid/",
    "https://www.georgetown.edu/tuition-aid/financial-aid/",
    "https://www.bu.edu/finaid/",
    # Career module: remote-first & visa-sponsorship employers (2027/28)
    "https://www.linuxfoundation.org/mentorship",      # LFX paid remote
    "https://canonical.com/careers/all",              # remote-first global
    "https://www.palantir.com/careers/",              # UK Skilled Worker sponsor
    "https://careers.arm.com/",                       # UK graduate scheme sponsor
    "https://www.nvidia.com/en-us/about-nvidia/careers/university-recruiting/",
    "https://www.pinterestcareers.com/",
    "https://www.salesforce.com/company/careers/",
    "https://www.databricks.com/company/careers/open-positions",
    "https://stripe.com/jobs",
    "https://www.microsoft.com/en-us/university",     # Aspire / new-grad visas
    "https://www.novonordisk.com/careers",            # graduate programme, visa sponsorship
    "https://www.unhcr.org/careers.html",             # UNHCR internships/JPO, G-4/diplomatic
    "https://www.worldbank.org/en/about/careers",     # YPP / internships
    # M1 TLD dorking — regional universities w/ generous intl aid
    "https://www.rug.nl/education/scholarships/",                    # Groningen ERB
    "https://www.uu.se/en/education/scholarships",                   # Uppsala
    "https://www.aalto.fi/en/study-at-aalto/tuition-and-scholarships",
    "https://www.nus.edu.sg/oam/scholarships",                       # NUS
    "https://www.sutd.edu.sg/admissions/financial-aid/",             # SUTD
    "https://www.kyoto-u.ac.jp/en/education/admissions/financial-aid/",
    "https://study.unimelb.edu.au/how-to-apply/scholarships",        # Melbourne
    "https://www.unsw.edu.au/study/international-students/scholarships",
    "https://www.iisc.ac.in/admissions/",                            # IISc India
    "https://www.postech.ac.kr/eng/admissions/",                     # POSTECH
    "https://www.unist.ac.kr/en/admission/",                         # UNIST
    # M5 bilateral & development agency portals (beyond the Big 5)
    "https://www.koica.go.kr/",                                      # KOICA Korea
    "https://www.jica.go.jp/english/",                               # JICA Japan
    "https://www.icdf.org.tw/english/",                              # TaiwanICDF
    "https://nus.edu.sg/oam/singa",                                  # SINGA Singapore
    "https://www.vliruos.be/",                                       # VLIR-UOS Belgium
    "https://www.nuffic.nl/en/scholarships",                         # NL Scholarship
    "https://www.sbfi.admin.ch/en/swiss-government-excellence-scholarships",
    "https://nawa.gov.pl/en/",                                       # NAWA Poland
    "https://www.isdb.org/scholarship-programmes",                   # IsDB
    "https://the.akdn/en/resources/",                                # Aga Khan Foundation
]

# Link/text patterns treated as scholarship-ish when crawling official sites
INSTITUTION_LINK_RE = (
    "scholarship", "financial-aid", "financialaid", "grant", "award",
    "bursary", "fellowship", "assistantship", "funding", "tuition",
    "endowment", "need-based", "merit",
)

# GitHub repo-search queries for community-maintained opportunity lists.
# The search fetcher discovers repos dynamically so newly published lists
# are picked up without code changes.
GITHUB_SEARCH_QUERIES = [
    "scholarships list",
    "fully funded scholarships",
    "scholarship 2027",
    "scholarship 2028",
    "master scholarships",
    "internships 2026",
    "internships 2027",
    "software internships",
    "fellowships list",
    "remote internships",
    "young professionals program",
    "government scholarships developing countries",
    "visa sponsorship internship 2027",
    "graduate scheme visa sponsorship 2027",
    "remote internship worldwide stipend",
    "linux foundation mentorship",
    "new grad visa sponsorship relocation",
    "fully funded masters developing countries",
    "need based scholarship international students",
    "departmental fellowship computer science",
    "summer research program undergraduate stipend",
    "young professionals program 2027",
    "government scholarship 2028 application",
]
