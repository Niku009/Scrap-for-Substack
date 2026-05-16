"""
Decide which archive items / posts qualify as "full public articles".

We're strict: we want long-form public newsletters only. Everything else
is rejected with a human-readable reason that the caller can log.
"""

from __future__ import annotations

from typing import Any

# Substack `type` values we accept. Everything else (podcast, video,
# thread, image_post, etc.) is rejected.
_ACCEPTED_TYPES: frozenset[str] = frozenset({"newsletter"})

# `audience` values that mean "anyone can read the full post".
# only_paid -> paywalled; we always skip those.
_PUBLIC_AUDIENCES: frozenset[str] = frozenset({"everyone", "only_free"})

# Minimum word count for a post to be considered an article (not a short
# update / note-like post).
_MIN_WORDCOUNT = 250


def archive_item_reason(item: dict[str, Any]) -> str | None:
    """
    Pre-filter an archive listing item using cheap metadata only.

    Returns None if the item *might* qualify (caller should still fetch
    the full post and re-check with `post_reason`). Returns a string
    explaining the rejection otherwise.
    """

    post_type = (item.get("type") or "").lower()
    if post_type not in _ACCEPTED_TYPES:
        return f"type={post_type!r}"

    audience = (item.get("audience") or "").lower()
    if audience not in _PUBLIC_AUDIENCES:
        return f"audience={audience!r}"

    if item.get("podcast_url"):
        return "has_podcast_url"
    if item.get("podcast_upload_id"):
        return "has_podcast_upload"
    if item.get("video_upload_id"):
        return "has_video_upload"

    canonical = item.get("canonical_url") or ""
    if "/note/" in canonical or "/notes/" in canonical:
        return "looks_like_note"

    if not item.get("slug"):
        return "no_slug"

    return None


def post_reason(post: dict[str, Any]) -> str | None:
    """
    Final filter using the full post JSON (includes wordcount and body).

    Returns None if the post is a keeper.
    """

    # Re-validate using full post payload (some flags only appear here).
    cheap = archive_item_reason(post)
    if cheap is not None:
        return cheap

    if post.get("videoUpload"):
        return "videoUpload_set"
    if post.get("podcast_url"):
        return "podcast_url_set"

    wc = post.get("wordcount")
    if isinstance(wc, int) and wc < _MIN_WORDCOUNT:
        return f"wordcount={wc}<{_MIN_WORDCOUNT}"

    body_html = post.get("body_html") or ""
    if not body_html.strip():
        return "empty_body_html"

    # Defensive: detect "subscribe to read" preview pages even though
    # audience said everyone (extremely rare but cheap to check).
    lowered = body_html[:4000].lower()
    paywall_signals = (
        "subscribe to read",
        "this post is for paid subscribers",
        "this post is for paying subscribers",
        "this post is only available",
    )
    if any(sig in lowered for sig in paywall_signals):
        return "paywall_text_in_body"

    return None
