#!/usr/bin/env python3
"""Generate Hugo markdown content files from data/archive.json."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
HASHTAG_RE = re.compile(r"(?:^|\s)[#＃][^\s#＃.,!?;:()\[\]{}\"'<>]+")


def strip_hashtags(text: str) -> str:
    """Remove hashtags from post text and trim surrounding whitespace."""
    cleaned = HASHTAG_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def format_jst_title(iso_str: str) -> str:
    if not iso_str:
        return ""
    if iso_str.endswith("Z"):
        iso_str = iso_str[:-1] + "+00:00"
    dt = datetime.fromisoformat(iso_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(JST).strftime("%Y/%m/%d %H:%M")


def get_representative_image(thread: dict) -> dict | None:
    for post in thread.get("posts", []):
        images = post.get("images") or []
        if images:
            return images[0]
    return None


def main() -> int:
    data_path = Path(os.environ.get("DATA_PATH", "data/archive.json"))
    content_dir = Path(os.environ.get("HUGO_CONTENT_DIR", "content/threads"))

    if not data_path.exists():
        print(f"Archive not found at {data_path}, skipping Hugo content generation.")
        return 0

    archive = json.loads(data_path.read_text(encoding="utf-8"))
    content_dir.mkdir(parents=True, exist_ok=True)

    for thread in archive.get("threads", []):
        rkey = thread["rkey"]
        raw_posts = sorted(thread.get("posts", []), key=lambda p: p.get("createdAt", ""))
        posts = [
            {**p, "text": strip_hashtags(p.get("text", ""))}
            for p in raw_posts
        ]
        frontmatter = {
            "title": format_jst_title(thread.get("createdAt", "")),
            "date": thread.get("createdAt", ""),
            "tags": thread.get("tags", []),
            "rkey": rkey,
            "postCount": len(posts),
            "representativeImage": get_representative_image(thread),
            "posts": posts,
        }
        md_path = content_dir / f"{rkey}.md"
        md_path.write_text(json.dumps(frontmatter, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
