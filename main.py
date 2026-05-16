"""
Substack Article Scraper - entry point.

Iterates a fixed list of `https://substack.com/@<handle>` profile URLs,
collects up to ARTICLES_PER_AUTHOR full public articles from each, and
exports everything to `output/substack_articles.md`.

Run:
    .venv\\Scripts\\Activate.ps1
    python main.py
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from playwright.async_api import async_playwright

from scraper.article_scraper import fetch_article
from scraper.markdown_exporter import write_markdown
from scraper.profile_scraper import (
    list_candidate_articles,
    resolve_publication,
)
from scraper.utils import Article, log, polite_sleep

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

PROFILES: list[str] = [
    "https://substack.com/@chamath",
    "https://substack.com/@semianalysis",
    "https://substack.com/@damnang",
    "https://substack.com/@photoncap",
    "https://substack.com/@opinionai",
    "https://substack.com/@natesnewsletter",
    "https://substack.com/@vikramskr",
    "https://substack.com/@richholmes",
    "https://substack.com/@peterdiamandis",
    "https://substack.com/@piratewires",
    "https://substack.com/@wallstreetbaku",
    "https://substack.com/@drlaureningram",
    "https://substack.com/@ashleevance",
    "https://substack.com/@jasonschips",
    "https://substack.com/@nuttycld",
    "https://substack.com/@thedreydossier",
    "https://substack.com/@bepresearch",
    "https://substack.com/@wyndo",
    "https://substack.com/@dariadecrypteia",
    "https://substack.com/@rasbt",
    "https://substack.com/@rubendominguez",
    "https://substack.com/@benlang",
]

ARTICLES_PER_AUTHOR = 20

OUTPUT_PATH = Path(__file__).parent / "output" / "substack_articles.md"

HEADLESS = True

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36"
)


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


async def scrape_one_profile(
    profile_url: str, req, browser_ctx
) -> tuple[str, list[Article]]:
    """Run the full pipeline for a single creator. Never raises."""

    log.info("==== %s ====", profile_url)
    try:
        pub = await resolve_publication(req, profile_url)
    except Exception as exc:
        log.error("  failed to resolve publication: %s", exc)
        return (profile_url, [])

    log.info(
        "  author=%r  publication=%r  api_base=%s",
        pub.author_name,
        pub.publication_name,
        pub.api_base,
    )

    try:
        candidates = await list_candidate_articles(
            req, pub, target_count=ARTICLES_PER_AUTHOR
        )
    except Exception as exc:
        log.error("  failed to list archive: %s", exc)
        return (pub.author_name, [])

    log.info("  %d candidate articles after archive filter", len(candidates))

    kept: list[Article] = []
    for meta in candidates:
        if len(kept) >= ARTICLES_PER_AUTHOR:
            break
        try:
            art = await fetch_article(req, browser_ctx, pub, meta)
        except Exception as exc:
            log.warning("    error on %s: %s", meta.slug, exc)
            art = None
        if art is not None:
            kept.append(art)
        await polite_sleep(1.2, 0.8)

    log.info("  kept %d/%d articles for %s", len(kept), ARTICLES_PER_AUTHOR, pub.author_name)
    return (pub.author_name, kept)


async def run() -> None:
    log.info("starting Substack scraper for %d profiles", len(PROFILES))
    log.info("output -> %s", OUTPUT_PATH)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=HEADLESS)
        browser_ctx = await browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1366, "height": 900},
            locale="en-US",
        )
        req = await p.request.new_context(
            extra_http_headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-US,en;q=0.9",
            }
        )

        results: list[tuple[str, list[Article]]] = []
        try:
            for url in PROFILES:
                try:
                    results.append(await scrape_one_profile(url, req, browser_ctx))
                except Exception as exc:
                    log.error("unhandled error for %s: %s", url, exc)
                    results.append((url, []))
                await polite_sleep(1.2, 0.8)
        finally:
            await req.dispose()
            await browser_ctx.close()
            await browser.close()

    write_markdown(OUTPUT_PATH, results)

    total = sum(len(a) for _, a in results)
    log.info("done. %d articles across %d profiles.", total, len(results))


if __name__ == "__main__":
    asyncio.run(run())
