#!/usr/bin/env python3
"""Generate Hugo markdown content files from data/archive.json."""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

try:
    from google import genai
except ImportError:
    genai = None

try:
    from PIL import Image
except ImportError:
    Image = None

JST = ZoneInfo("Asia/Tokyo")
HASHTAG_RE = re.compile(r"(?:^|\s)[#＃][^\s#＃.,!?;:()\[\]{}\"'<>]+")
JST_TITLE_RE = re.compile(r"^\d{4}/\d{2}/\d{2} \d{2}:\d{2}$")
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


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


def load_existing_title(md_path: Path) -> str | None:
    """Return existing non-timestamp title from markdown frontmatter if present."""
    if not md_path.exists():
        return None
    try:
        data = json.loads(md_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    title = (data.get("title") or "").strip()
    if not title or JST_TITLE_RE.match(title):
        return None
    return title


def generate_title_with_gemini(
    client: object,
    model: str,
    posts: list[dict],
    tags: list[str],
    rep_image: dict | None,
) -> str | None:
    """Generate a concise Japanese article title from post texts, tags, and representative image."""
    texts = [p.get("text", "").strip() for p in posts if p.get("text", "").strip()]
    body_text = "\n\n".join(texts)

    prompt = (
        "以下のSNS投稿の本文・タグ・画像を参考に、ブログ記事のタイトルを日本語で1つだけ生成してください。\n"
        "条件:\n"
        "- 20文字以内でシンプル・簡潔にまとめる（厳守）\n"
        "- タイトルのみを出力する（カギカッコ「」や引用符、説明文は不要）\n"
        "- 本文が短い、または画像のみの場合は、タグや画像の内容からタイトルを付ける\n"
    )
    if tags:
        prompt += f"\nタグ: {', '.join(tags)}\n"
    if body_text:
        prompt += f"\n本文:\n{body_text}\n"

    contents: list[object] = [prompt]
    if rep_image and Image is not None:
        img_path = Path(rep_image.get("path", ""))
        if img_path.exists():
            try:
                with Image.open(img_path) as img:
                    contents.append(img.copy())
            except Exception as exc:
                print(f"Warning: failed to open image {img_path}: {exc}")

    try:
        response = client.models.generate_content(model=model, contents=contents)
        title = (response.text or "").strip().splitlines()[0].strip("「」\"' ")
        return title or None
    except Exception as exc:
        print(f"Warning: Gemini title generation failed: {exc}")
        return None


def main() -> int:
    if load_dotenv is not None:
        load_dotenv()

    data_path = Path(os.environ.get("DATA_PATH", "data/archive.json"))
    content_dir = Path(os.environ.get("HUGO_CONTENT_DIR", "content/threads"))
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_model = os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL

    client = None
    if api_key and genai is not None:
        client = genai.Client(api_key=api_key)

    if not data_path.exists():
        print(f"Archive not found at {data_path}, skipping Hugo content generation.")
        return 0

    archive = json.loads(data_path.read_text(encoding="utf-8"))
    content_dir.mkdir(parents=True, exist_ok=True)

    for thread in archive.get("threads", []):
        rkey = thread["rkey"]
        md_path = content_dir / f"{rkey}.md"
        raw_posts = sorted(thread.get("posts", []), key=lambda p: p.get("createdAt", ""))
        posts = [
            {**p, "text": strip_hashtags(p.get("text", ""))}
            for p in raw_posts
        ]
        rep_image = get_representative_image(thread)

        tags = thread.get("tags", [])
        title = load_existing_title(md_path)
        if title is None and client is not None:
            title = generate_title_with_gemini(client, gemini_model, posts, tags, rep_image)
            if title:
                print(f"Generated title for {rkey}: {title}")
                time.sleep(1.0)
        if not title:
            title = format_jst_title(thread.get("createdAt", ""))

        frontmatter = {
            "title": title,
            "date": thread.get("createdAt", ""),
            "tags": thread.get("tags", []),
            "rkey": rkey,
            "postCount": len(posts),
            "representativeImage": rep_image,
            "posts": posts,
        }
        md_path.write_text(json.dumps(frontmatter, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
