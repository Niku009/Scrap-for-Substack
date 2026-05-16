# Web Scraping Project — Substack as a Case Study

A production-grade **web scraping** project written in Python that
demonstrates a complete pipeline:

1. **Reverse-engineer** a JavaScript-heavy modern website
2. **Render** dynamic pages with a real browser
3. **Filter** content with strict, declarative rules
4. **Clean** noisy HTML into normalised text
5. **Export** a single structured artifact ready for downstream use
   (LLM training, RAG, research datasets, etc.)

The **working example** scrapes the latest 20 public, long-form articles
from each of **22 Substack creator profiles** and produces a single
~5 MB markdown file containing 299 cleaned articles.

The same architecture (resolve → list → filter → fetch → clean → export)
generalises to almost any structured-content site: swap the three
endpoints/selectors in `scraper/profile_scraper.py` and
`scraper/article_scraper.py` and the rest of the pipeline is reusable.

---

## Tech stack

- **Python 3.13** — async / dataclasses
- **Playwright (Chromium)** — real-browser rendering + HTTP request context
  (TLS, cookies, realistic User-Agent)
- **BeautifulSoup4 + lxml** — HTML parsing and cleaning
- **asyncio** — concurrent-friendly pipeline
- **No Selenium**, no third-party HTML-to-markdown library — the cleaner is
  a small purpose-built converter so we have full control over what
  Substack-specific noise is stripped

---

## How the scraper works (Substack example)

`/@handle` profile pages on Substack only render ~3 pinned posts plus a
notes feed, so scraping the visible HTML is useless for "give me the
latest 20 articles". A short investigation showed Substack exposes clean
JSON endpoints that the front-end itself uses:

| Step | Endpoint | Purpose |
|------|----------|---------|
| 1. Resolve handle → publication | `https://substack.com/api/v1/user/<handle>/public_profile` | user id, display name, primary publication subdomain |
| 2. List articles (paginated) | `https://<subdomain>.substack.com/api/v1/archive?sort=new&limit=12&offset=N` | newest-first list with `type`, `audience`, `slug`, `canonical_url`, `post_date` |
| 3. Get article body | `https://<subdomain>.substack.com/api/v1/posts/<slug>` | full `body_html`, `wordcount`, `publishedBylines` |

All HTTP traffic still flows through **Playwright** (`p.request.new_context`
gives us a browser-grade network stack with TLS + cookies + UA), and the
scraper falls back to **full Chromium page rendering + BeautifulSoup** if
the JSON API ever fails for an individual post — so the same code handles
both API-driven and DOM-only sites.

### Filtering rules

A post is **kept** only if every condition holds:

- `type == "newsletter"` — drops podcasts, videos, threads, image posts
- `audience in {"everyone", "only_free"}` — drops `only_paid` (paywalled)
- `podcast_url` / `podcast_upload_id` / `video_upload_id` are null
- `canonical_url` does not contain `/note/`
- `wordcount >= 250` — drops short-form / mini updates
- `body_html` doesn't contain a "subscribe to read" paywall marker
- The cleaned markdown is at least 200 words

These map 1:1 to the project requirements: ignore paid, ignore notes,
ignore videos, ignore podcasts, ignore image-only / short posts.

---

## Setup

```powershell
git clone https://github.com/Niku009/Scrap-for-Substack.git
cd Scrap-for-Substack
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
```

## Run

```powershell
python main.py
```

Edit the `PROFILES` list at the top of `main.py` to scrape different
creators. The full job takes ~17 minutes for 22 profiles (it sleeps
politely between articles to avoid Substack's rate limiter) and writes
the final artifact to `output/substack_articles.md`.

---

## Project layout

```
.
├── main.py                       entry point + profile list
├── requirements.txt
├── output/
│   └── substack_articles.md      final deliverable (5 MB, 299 articles)
└── scraper/
    ├── __init__.py
    ├── utils.py                  logger, retry, polite sleep, HTML → markdown cleaner
    ├── filters.py                paid / podcast / video / short / note rejection
    ├── profile_scraper.py        handle → publication → paginated archive listing
    ├── article_scraper.py        per-post JSON fetch + headless render fallback
    └── markdown_exporter.py      writes the spec-format .md
```

## Output format

```markdown
# Author: Chamath Palihapitiya

## Article 1

### Title

SpaceX and Anthropic 300MW Compute Partnership

### URL

https://chamath.substack.com/p/what-i-read-this-week-183

### Published

2026-05-09

### Content

(full cleaned markdown body, with headings / paragraphs / lists /
blockquotes / inline links preserved)

---

## Article 2
...
```

---

## Production-quality features

- **Exponential retry** on every API call (3 attempts).
- **429 rate-limit aware** — retry delays jump to 10s / 20s / 40s when the
  response status is 429, instead of the normal 1.5s / 3s / 6s.
- **Polite delays** (`1.2s + 0–0.8s` jitter) between every article fetch.
- **Per-profile isolation** — one creator failing never aborts the run.
- **Per-article isolation** — one bad post is logged and skipped.
- **HTML → markdown cleaner** strips subscribe widgets, share dialogs,
  poll embeds, podcast players, footnote anchors, recommendation widgets,
  and Substack's design-system chrome, while preserving headings,
  paragraphs, blockquotes, lists, and inline links.
- **Duplicate prevention** by slug + canonical URL.
- **Graceful degradation** — if the JSON API breaks, the same article is
  re-fetched by rendering the canonical page with Chromium and parsing
  `div.available-content` with BeautifulSoup.

---

## Run statistics from the bundled output

- **22 profiles** processed
- **20 authors** contributed content (2 produced 0 articles — see below)
- **299 articles** kept after all filters
- **~17 min** total runtime
- **0 hard failures** — every transient error was retried, logged, or
  skipped without aborting the run

### Why some authors contribute 0 articles

This is **correct behaviour**, not a bug:

- `@natesnewsletter` — the publication is 100% podcasts (`type == "podcast"`
  for every entry in its archive), so nothing passes the long-form filter.
- `@piratewires` — every newsletter in its archive is `audience == "only_paid"`
  (fully paywalled), so nothing passes the public-content filter.

The scraper logs these decisions but continues to process the remaining
profiles.

---

## Generalising to other sites

The pipeline is intentionally split into three layers:

1. **Discovery** (`profile_scraper.py`) — given a creator URL, produce a
   list of candidate article URLs. Swap this module for any site's
   "latest posts" page (sitemap, RSS, archive, infinite scroll, etc.).
2. **Extraction** (`article_scraper.py`) — given an article URL, return a
   normalised `Article` record. Swap the body selector / API call.
3. **Filtering + cleaning + export** (`filters.py`, `utils.py`,
   `markdown_exporter.py`) — site-agnostic and reusable as-is.

So although the working example targets Substack, the project doubles as a
template for any "scrape the last N articles from N authors and produce
one clean markdown corpus" task.
