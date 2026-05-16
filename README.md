# Substack Article Scraper

Scrapes the latest **20 public, long-form articles** from each of 22 Substack
creator profiles and writes the result into a single Markdown file at
`output/substack_articles.md`.

Built with **Python + Playwright + BeautifulSoup4** (no Selenium).

---

## How it works

Before writing the scraper, I probed the actual page/API structure that
Substack uses. The `/@handle` profile pages only show ~3 pinned posts and
some notes, so HTML scraping the profile is useless. Substack does expose
well-structured JSON endpoints however, which is what this scraper uses:

| Step | Endpoint | Purpose |
|------|----------|---------|
| 1. Resolve handle → publication | `https://substack.com/api/v1/user/<handle>/public_profile` | user id, display name, primary publication subdomain |
| 2. List articles (paginated) | `https://<subdomain>.substack.com/api/v1/archive?sort=new&limit=12&offset=N` | newest-first list of posts with `type`, `audience`, `slug`, `canonical_url`, `post_date` |
| 3. Get article body | `https://<subdomain>.substack.com/api/v1/posts/<slug>` | full `body_html`, `wordcount`, `publishedBylines` |

All HTTP traffic still goes through **Playwright** (`p.request.new_context`),
which gives us a browser-grade network stack with TLS + cookies + UA, and the
scraper falls back to **full Chromium page rendering + BeautifulSoup** if the
JSON API ever fails for a specific post.

### Filtering rules

A post is **kept** only if all of the following are true:

- `type == "newsletter"` (drops podcasts, videos, threads, image posts)
- `audience in {"everyone", "only_free"}` (drops `only_paid`)
- `podcast_url` / `podcast_upload_id` / `video_upload_id` are null
- `canonical_url` is not a `/note/`
- `wordcount >= 250` (drops short posts / mini-updates)
- `body_html` does not contain a "subscribe to read" paywall marker
- The cleaned markdown is at least 200 words

---

## Setup

```powershell
cd substack_scraper
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
```

## Run

```powershell
python main.py
```

Edit the `PROFILES` list at the top of `main.py` to scrape different creators.

The full job takes ~17 minutes for 22 profiles (it sleeps politely between
articles to avoid Substack's rate limiter) and produces a single
`output/substack_articles.md` file.

---

## Project layout

```
substack_scraper/
├── main.py                       entry point
├── requirements.txt
├── output/
│   └── substack_articles.md      final output
└── scraper/
    ├── __init__.py
    ├── utils.py                  logger, retry, polite_sleep, HTML→markdown cleaner
    ├── filters.py                paid / podcast / video / short / note rejection
    ├── profile_scraper.py        handle → publication → paginated archive listing
    ├── article_scraper.py        per-post JSON fetch + headless render fallback
    └── markdown_exporter.py      writes the final .md in the spec format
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

(full cleaned markdown body)

---

## Article 2
...
```

## Reliability features

- **Exponential backoff retries** on every API call (3 attempts).
- **429 rate-limit aware** — retry delays jump to 10s / 20s / 40s on 429s.
- **Polite delays** (`1.2s + 0–0.8s` jitter) between every article fetch.
- **Per-profile isolation** — one creator failing never aborts the run.
- **Per-article isolation** — one bad post is logged and skipped.
- **HTML→markdown cleaner** strips subscribe widgets, share dialogs, poll
  embeds, podcast players, footnote anchors, recommendation widgets, and
  Substack's design-system chrome — while preserving headings, paragraphs,
  blockquotes, lists, and inline links.
- **Duplicate prevention** by slug + canonical URL.

## Known behaviour

Some publications legitimately produce **0 qualifying articles** because they
are 100% podcast (`natesnewsletter`) or 100% paywalled (`piratewires`). This
is correct behaviour per the spec — those publications simply do not have
any "full public articles" to scrape. They are listed in the run summary
but contribute no sections to the markdown file.
