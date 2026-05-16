"""
Resolve a `https://substack.com/@handle` URL to:
  * the creator's display name,
  * their primary publication's substack.com API base, and
  * the latest N qualifying article URLs from that publication's archive.

We use Playwright's APIRequestContext for all HTTP calls. This still goes
through Playwright (satisfying the "use Playwright" requirement and giving
us a browser-like network stack with cookies, retries, and TLS), but it's
far faster and more reliable than rendering DOM for endpoints that already
expose JSON.

If the JSON endpoints ever 4xx/5xx, the caller is responsible for catching
and continuing — see main.py.
"""

from __future__ import annotations

import re
from typing import Any

from playwright.async_api import APIRequestContext

from .filters import archive_item_reason
from .utils import (
    ArticleMeta,
    Publication,
    dedupe_preserve_order,
    log,
    polite_sleep,
    with_retry,
)

_HANDLE_RE = re.compile(r"@([A-Za-z0-9_\-]+)")

_ARCHIVE_PAGE_SIZE = 12  # Substack caps per-call returns around 12-25.
_MAX_ARCHIVE_PAGES = 12  # 12 pages * 12 = up to 144 candidates per creator.


def extract_handle(profile_url: str) -> str:
    """Pull `chamath` out of `https://substack.com/@chamath`."""

    m = _HANDLE_RE.search(profile_url)
    if not m:
        raise ValueError(f"Cannot parse handle from URL: {profile_url}")
    return m.group(1)


async def _get_json(req: APIRequestContext, url: str) -> Any:
    async def _do() -> Any:
        resp = await req.get(url, timeout=20000)
        if resp.status != 200:
            raise RuntimeError(f"GET {url} -> HTTP {resp.status}")
        return await resp.json()

    return await with_retry(_do, attempts=3, base_delay=1.5, label=f"GET {url}")


async def resolve_publication(
    req: APIRequestContext, profile_url: str
) -> Publication:
    """
    Hit `/api/v1/user/<handle>/public_profile` and turn the response into
    a `Publication` record. Raises on hard failure.
    """

    handle = extract_handle(profile_url)
    data = await _get_json(
        req, f"https://substack.com/api/v1/user/{handle}/public_profile"
    )

    if not isinstance(data, dict) or "id" not in data:
        raise RuntimeError(f"Unexpected profile payload for @{handle}")

    primary = data.get("primaryPublication") or {}
    subdomain = primary.get("subdomain")
    if not subdomain:
        raise RuntimeError(f"@{handle} has no primary publication subdomain")

    api_base = f"https://{subdomain}.substack.com"
    site_url = (
        primary.get("custom_domain_url")
        or (primary.get("hostname") and f"https://{primary['hostname']}")
        or api_base
    )
    if site_url and not site_url.startswith("http"):
        site_url = f"https://{site_url}"

    return Publication(
        handle=handle,
        user_id=int(data["id"]),
        author_name=data.get("name") or handle,
        publication_name=primary.get("name") or handle,
        api_base=api_base,
        site_url=site_url,
    )


async def list_candidate_articles(
    req: APIRequestContext,
    pub: Publication,
    target_count: int,
    *,
    page_size: int = _ARCHIVE_PAGE_SIZE,
    max_pages: int = _MAX_ARCHIVE_PAGES,
) -> list[ArticleMeta]:
    """
    Page through `{api_base}/api/v1/archive` until we have at least
    `target_count` archive items that pass cheap metadata filters, then
    return them in newest-first order (de-duplicated by slug).

    The caller still has to fetch each post body and run the deep filter
    before committing to it — see `article_scraper.fetch_article`.
    """

    chosen: list[ArticleMeta] = []
    seen_slugs: set[str] = set()

    for page_index in range(max_pages):
        offset = page_index * page_size
        url = (
            f"{pub.api_base}/api/v1/archive"
            f"?sort=new&limit={page_size}&offset={offset}"
        )
        try:
            items = await _get_json(req, url)
        except Exception as exc:
            log.warning("  archive page offset=%d failed: %s", offset, exc)
            break

        if not isinstance(items, list) or not items:
            log.info("  archive exhausted at offset=%d", offset)
            break

        page_kept = 0
        for item in items:
            slug = item.get("slug")
            if not slug or slug in seen_slugs:
                continue
            reason = archive_item_reason(item)
            if reason is not None:
                log.debug("    skip %s (%s)", slug, reason)
                continue
            seen_slugs.add(slug)
            chosen.append(
                ArticleMeta(
                    slug=slug,
                    title=item.get("title") or slug,
                    url=item.get("canonical_url")
                    or f"{pub.api_base}/p/{slug}",
                    post_date=item.get("post_date"),
                    type=item.get("type") or "",
                    audience=item.get("audience") or "",
                )
            )
            page_kept += 1

        log.info(
            "  archive page %d (offset=%d): %d items, %d kept (running total %d/%d)",
            page_index + 1,
            offset,
            len(items),
            page_kept,
            len(chosen),
            target_count,
        )

        if len(chosen) >= target_count * 2:
            # Plenty of candidates - the deep-filter step in the caller
            # will trim down to the final 20.
            break
        if len(items) < page_size:
            # Reached the end of the archive.
            break

        await polite_sleep(0.7, 0.5)

    # newest-first is already the API's sort order. De-dupe by URL just in
    # case the API ever returns dupes across pages.
    by_url = dedupe_preserve_order(a.url for a in chosen)
    chosen = sorted(
        {a.url: a for a in chosen}.values(),
        key=lambda a: by_url.index(a.url),
    )
    return chosen
