"""
Render the final markdown file.

The structure follows the spec exactly:

    # Author: NAME

    ## Article 1
    ### Title
    TITLE
    ### URL
    URL
    ### Content
    CONTENT
    ---
    ## Article 2
    ...

Articles within an author block are written newest-first (the order in
which we appended them).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .utils import Article, log


def _fmt_date(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return iso


def _render_author_section(
    author: str, articles: list[Article]
) -> str:
    lines: list[str] = []
    lines.append(f"# Author: {author}")
    lines.append("")

    for i, art in enumerate(articles, start=1):
        date_str = _fmt_date(art.post_date)

        lines.append(f"## Article {i}")
        lines.append("")
        lines.append("### Title")
        lines.append("")
        lines.append(art.title)
        lines.append("")
        lines.append("### URL")
        lines.append("")
        lines.append(art.url)
        lines.append("")
        if date_str:
            lines.append("### Published")
            lines.append("")
            lines.append(date_str)
            lines.append("")
        lines.append("### Content")
        lines.append("")
        lines.append(art.content_markdown.strip())
        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)


def write_markdown(
    out_path: Path,
    grouped: Iterable[tuple[str, list[Article]]],
) -> None:
    """
    `grouped` is an iterable of (author_name, [articles...]) tuples in the
    order they should appear in the file.
    """

    out_path.parent.mkdir(parents=True, exist_ok=True)

    parts: list[str] = []
    parts.append("# Substack Articles")
    parts.append("")
    parts.append(
        f"_Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}._"
    )
    parts.append("")
    parts.append("---")
    parts.append("")

    total_articles = 0
    total_authors = 0
    for author, articles in grouped:
        if not articles:
            continue
        total_authors += 1
        total_articles += len(articles)
        parts.append(_render_author_section(author, articles))
        parts.append("")  # blank line between authors

    out_path.write_text("\n".join(parts), encoding="utf-8")
    log.info(
        "wrote %s  (%d authors, %d articles)",
        out_path,
        total_authors,
        total_articles,
    )
