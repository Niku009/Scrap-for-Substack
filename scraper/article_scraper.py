"""
Fetch a single Substack post and convert it into a clean `Article` record.

Primary path: hit `{api_base}/api/v1/posts/{slug}` which returns the full
post JSON including `body_html`. This is the same payload Substack's own
front-end uses, so it always reflects the real publication state.

Fallback path: if the JSON endpoint fails (e.g. 403 on a custom-domain-only
publication), render the canonical URL with Playwright and pull the body
from the rendered DOM using BeautifulSoup.
"""

from __future__ import annotations

from typing import Any

from bs4 import BeautifulSoup
from playwright.async_api import APIRequestContext, BrowserContext

from .filters import post_reason
from .utils import (
    Article,
    ArticleMeta,
    Publication,
    html_to_markdown,
    log,
    with_retry,
)


async def _fetch_post_json(
    req: APIRequestContext, api_base: str, slug: str
) -> dict[str, Any] | None:
    url = f"{api_base}/api/v1/posts/{slug}"

    async def _do() -> dict[str, Any]:
        resp = await req.get(url, timeout=20000)
        if resp.status != 200:
            raise RuntimeError(f"GET {url} -> HTTP {resp.status}")
        data = await resp.json()
        if not isinstance(data, dict):
            raise RuntimeError(f"GET {url} returned non-object JSON")
        return data

    try:
        return await with_retry(_do, attempts=3, base_delay=1.5, label=f"post {slug}")
    except Exception as exc:
        log.warning("    post JSON failed for %s: %s", slug, exc)
        return None


async def _render_post_html(
    browser_ctx: BrowserContext, url: str
) -> str | None:
    """Headless fallback: render the article page and return body innerHTML."""

    async def _do() -> str:
        page = await browser_ctx.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                await page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                pass
            # Substack's article body lives in .available-content (or
            # .single-post-container .body).
            for sel in [
                "div.available-content",
                "div.post-content .body",
                "article .body",
            ]:
                el = await page.query_selector(sel)
                if el:
                    return await el.inner_html()
            return await page.content()
        finally:
            await page.close()

    try:
        return await with_retry(_do, attempts=2, base_delay=2.0, label=f"render {url}")
    except Exception as exc:
        log.warning("    render fallback failed for %s: %s", url, exc)
        return None


def _resolve_author(
    post: dict[str, Any] | None, fallback: str
) -> str:
    if not post:
        return fallback
    bylines = post.get("publishedBylines") or []
    names: list[str] = []
    for b in bylines:
        if not isinstance(b, dict):
            continue
        name = (b.get("name") or "").strip()
        if name:
            names.append(name)
    if names:
        return ", ".join(names)
    return fallback


async def fetch_article(
    req: APIRequestContext,
    browser_ctx: BrowserContext,
    pub: Publication,
    meta: ArticleMeta,
) -> Article | None:
    """
    Fetch and clean a single article. Returns None if the post fails the
    final filter check, has no body, or both the API and render paths fail.
    """

    post = await _fetch_post_json(req, pub.api_base, meta.slug)

    body_html = ""
    used_fallback = False
    if post:
        reason = post_reason(post)
        if reason is not None:
            log.info("    drop %s (%s)", meta.slug, reason)
            return None
        body_html = post.get("body_html") or ""
    else:
        used_fallback = True

    if not body_html:
        log.info("    falling back to render for %s", meta.url)
        rendered = await _render_post_html(browser_ctx, meta.url)
        if not rendered:
            return None
        # Build a fake post dict so the filter still runs.
        soup = BeautifulSoup(rendered, "lxml")
        body_html = str(soup)
        fake_post = {
            "body_html": body_html,
            "audience": meta.audience or "everyone",
            "type": meta.type or "newsletter",
            "wordcount": len(soup.get_text(" ", strip=True).split()),
        }
        reason = post_reason(fake_post)
        if reason is not None:
            log.info("    drop %s after render (%s)", meta.slug, reason)
            return None
        used_fallback = True

    markdown = html_to_markdown(body_html)
    if not markdown or len(markdown.split()) < 200:
        log.info(
            "    drop %s (markdown too short: %d words)",
            meta.slug,
            len(markdown.split()),
        )
        return None

    author = _resolve_author(post, pub.author_name)
    title = (post.get("title") if post else None) or meta.title
    post_date = (post.get("post_date") if post else None) or meta.post_date

    log.info(
        "    ok   %s  (%s, %d words%s)",
        meta.slug,
        post_date or "?",
        len(markdown.split()),
        ", rendered" if used_fallback else "",
    )

    return Article(
        author=author,
        title=title.strip(),
        url=meta.url,
        post_date=post_date,
        content_markdown=markdown,
    )
