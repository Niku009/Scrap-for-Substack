"""
Shared utilities: logging, async retry, polite sleep, and HTML -> markdown
text cleaning.

The HTML cleaner is intentionally hand-written (no html2text dependency) so
we have tight control over what Substack quirks we strip: subscribe boxes,
poll widgets, embedded buttons, footnote anchors, recommended-post widgets,
etc.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import sys
from dataclasses import dataclass
from typing import Awaitable, Callable, Iterable, TypeVar

from bs4 import BeautifulSoup, NavigableString, Tag


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


def get_logger(name: str = "substack_scraper") -> logging.Logger:
    """Create (or return) a project-wide logger with a clean console format."""

    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s  %(levelname)-7s  %(message)s",
            datefmt="%H:%M:%S",
        )
    )
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger


log = get_logger()


# ---------------------------------------------------------------------------
# Async helpers
# ---------------------------------------------------------------------------

T = TypeVar("T")


async def polite_sleep(base: float = 1.0, jitter: float = 0.8) -> None:
    """Sleep `base + uniform(0, jitter)` seconds to avoid hammering the API."""

    await asyncio.sleep(base + random.random() * jitter)


async def with_retry(
    fn: Callable[[], Awaitable[T]],
    *,
    attempts: int = 3,
    base_delay: float = 1.5,
    label: str = "",
) -> T:
    """
    Run `fn` with exponential backoff. The last exception is re-raised on
    failure. If the error message includes a 429 status, we wait much
    longer (10s, 20s, 40s...) so Substack's rate limiter resets.
    """

    last_exc: Exception | None = None
    for i in range(1, attempts + 1):
        try:
            return await fn()
        except Exception as exc:  # noqa: BLE001 - we want broad catch
            last_exc = exc
            if i == attempts:
                break
            if "429" in str(exc):
                delay = 10.0 * (2 ** (i - 1)) + random.random() * 2
            else:
                delay = base_delay * (2 ** (i - 1)) + random.random()
            log.warning(
                "[retry %d/%d] %s failed (%s) - sleeping %.1fs",
                i,
                attempts,
                label or fn.__name__,
                exc,
                delay,
            )
            await asyncio.sleep(delay)
    assert last_exc is not None
    raise last_exc


# ---------------------------------------------------------------------------
# Text + HTML cleaning
# ---------------------------------------------------------------------------


_WHITESPACE_RE = re.compile(r"[ \t]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\ufeff]")


# CSS classes / tag patterns that are pure noise inside Substack posts.
# Matched as a substring against the element's combined class string.
_NOISE_CLASS_SUBSTRINGS: tuple[str, ...] = (
    "subscribe-widget",
    "subscription-widget",
    "subscribePrompt",
    "subscribe-cta",
    "share-dialog",
    "share-link",
    "poll-embed",
    "poll-container",
    "audio-embed-player",
    "podcast-player",
    "comments-button",
    "like-button",
    "publication-recommendations",
    "post-footer",
    "footnote-anchor",
    "footnote-hovercard",
    "image-link-expand",
    "captioned-button-wrap",
    "button-wrapper",
)


# Tag names that we always strip entirely.
_NOISE_TAG_NAMES: frozenset[str] = frozenset(
    {
        "script",
        "style",
        "noscript",
        "svg",
        "iframe",
        "form",
        "button",
        "input",
        "select",
        "textarea",
    }
)


def _is_noise(tag: Tag) -> bool:
    name = getattr(tag, "name", None)
    if name in _NOISE_TAG_NAMES:
        return True
    attrs = getattr(tag, "attrs", None)
    if not attrs:
        return False
    classes = " ".join(attrs.get("class", []) or [])
    if not classes:
        return False
    for needle in _NOISE_CLASS_SUBSTRINGS:
        if needle in classes:
            return True
    return False


def _strip_noise(soup: BeautifulSoup) -> None:
    # Iterate with a stale snapshot, but skip anything a previous decompose
    # already detached from the tree (attrs becomes None on detached tags).
    for tag in list(soup.find_all(True)):
        if getattr(tag, "attrs", None) is None:
            continue
        if _is_noise(tag):
            tag.decompose()


def _inline_text(tag: Tag) -> str:
    """
    Convert an inline-ish element to a markdown string. Handles links and
    common emphasis tags. Recursive on children so nested formatting works.
    """

    parts: list[str] = []
    for child in tag.children:
        if isinstance(child, NavigableString):
            parts.append(str(child))
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name
        text = _inline_text(child).strip()
        if not text and name not in {"br"}:
            continue
        if name == "a":
            href = child.get("href", "").strip()
            if href and not href.startswith("#"):
                parts.append(f"[{text}]({href})")
            else:
                parts.append(text)
        elif name in {"strong", "b"}:
            parts.append(f"**{text}**")
        elif name in {"em", "i"}:
            parts.append(f"*{text}*")
        elif name == "code":
            parts.append(f"`{text}`")
        elif name == "br":
            parts.append("\n")
        elif name in {"sup", "sub"}:
            parts.append(text)
        else:
            parts.append(text)
    return "".join(parts)


def _block_text(tag: Tag, depth: int = 0) -> str:
    """
    Convert a block-level element to a markdown chunk. Returns multi-line
    text or an empty string if the element collapsed to nothing.
    """

    if not isinstance(tag, Tag):
        return ""
    name = (tag.name or "").lower()

    if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        level = int(name[1])
        # Inside post body we never want H1 (the article title is rendered
        # separately by the exporter); demote h1 -> h2 for readability.
        if level == 1:
            level = 2
        return f"\n\n{'#' * level} {_inline_text(tag).strip()}\n"

    if name == "p":
        text = _inline_text(tag).strip()
        return f"\n\n{text}" if text else ""

    if name == "blockquote":
        inner = "\n".join(
            _block_text(c, depth + 1) for c in tag.find_all(recursive=False)
        )
        if not inner.strip():
            inner = _inline_text(tag).strip()
        quoted = "\n".join(f"> {line}" if line else ">" for line in inner.strip().splitlines())
        return f"\n\n{quoted}" if quoted else ""

    if name in {"ul", "ol"}:
        ordered = name == "ol"
        out: list[str] = []
        for i, li in enumerate(tag.find_all("li", recursive=False), start=1):
            marker = f"{i}." if ordered else "-"
            text = _inline_text(li).strip()
            if not text:
                continue
            out.append(f"{marker} {text}")
        return "\n\n" + "\n".join(out) if out else ""

    if name == "pre":
        code = tag.get_text("", strip=False)
        return f"\n\n```\n{code.rstrip()}\n```"

    if name == "hr":
        return "\n\n---"

    if name in {"figure"}:
        # Keep figcaption text only; drop the image (most Substack figures
        # are decorative for our text-first markdown).
        cap = tag.find("figcaption")
        if cap and cap.get_text(strip=True):
            return f"\n\n*{_inline_text(cap).strip()}*"
        return ""

    if name in {"img"}:
        # Drop standalone images; alt text occasionally has value.
        alt = (tag.get("alt") or "").strip()
        return f"\n\n*{alt}*" if alt else ""

    if name == "div":
        # Recurse into divs (Substack wraps content heavily).
        chunks = [_block_text(c, depth + 1) for c in tag.children if isinstance(c, Tag)]
        text = "".join(chunks).strip()
        if text:
            return f"\n\n{text}"
        # Fall back to inline text if no block children produced content.
        inline = _inline_text(tag).strip()
        return f"\n\n{inline}" if inline else ""

    # Default: treat as inline.
    text = _inline_text(tag).strip()
    return f"\n\n{text}" if text else ""


def html_to_markdown(body_html: str) -> str:
    """
    Convert a Substack `body_html` payload into clean, readable markdown.

    The output is deliberately lossy: subscribe widgets, share buttons,
    poll embeds, podcast players, and other Substack chrome are removed.
    Paragraph structure, headings, lists, blockquotes, and inline links
    are preserved.
    """

    if not body_html:
        return ""

    soup = BeautifulSoup(body_html, "lxml")
    _strip_noise(soup)

    # Walk top-level children of the body (lxml wraps fragments in <html><body>).
    container: Tag = soup.body or soup
    pieces = [_block_text(c) for c in container.children if isinstance(c, Tag)]
    text = "".join(pieces)

    # Normalisation pass.
    text = _ZERO_WIDTH_RE.sub("", text)
    text = _WHITESPACE_RE.sub(" ", text)
    text = _BLANK_LINES_RE.sub("\n\n", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Small data containers used across modules
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Publication:
    """Resolved publication metadata for a creator handle."""

    handle: str
    user_id: int
    author_name: str
    publication_name: str
    api_base: str   # e.g. https://chamath.substack.com  (always *.substack.com)
    site_url: str   # e.g. https://newsletter.semianalysis.com (may be custom)


@dataclass(slots=True)
class ArticleMeta:
    """An archive-listing entry that has passed all filters."""

    slug: str
    title: str
    url: str             # canonical_url
    post_date: str | None
    type: str
    audience: str


@dataclass(slots=True)
class Article:
    """A fully scraped article ready for markdown export."""

    author: str
    title: str
    url: str
    post_date: str | None
    content_markdown: str


def dedupe_preserve_order(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for it in items:
        if it not in seen:
            seen.add(it)
            out.append(it)
    return out
