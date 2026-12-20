#!/usr/bin/env python3
"""Sync Bluesky drawing log threads into an append-only JSON archive and JPEG images."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image

DEFAULT_API_BASE = "https://public.api.bsky.app/xrpc"
DEFAULT_DATA_PATH = "data/archive.json"
DEFAULT_IMAGES_DIR = "assets/images"
DEFAULT_RECENT_THREADS = 10
DEFAULT_SYNC_BUFFER_MINUTES = 60
HASHTAG_RE = re.compile(r"(?:^|\s)[#＃]([^\s#＃.,!?;:()\[\]{}\"'<>]+)")


def normalize_tag(tag: str) -> str:
    """Normalize a tag by stripping leading #/＃ and surrounding whitespace."""
    return tag.strip().lstrip("#＃").strip()


def parse_at_uri(uri: str) -> tuple[str, str, str]:
    """Parse at://did/collection/rkey into (repo, collection, rkey)."""
    if not uri.startswith("at://"):
        raise ValueError(f"Invalid AT URI: {uri}")
    parts = uri[5:].split("/")
    if len(parts) < 3:
        raise ValueError(f"Invalid AT URI: {uri}")
    return parts[0], parts[1], parts[2]


def at_uri_to_bsky_url(uri: str, handle_or_did: str | None = None) -> str:
    """Convert an AT URI to a https://bsky.app/profile/.../post/... URL."""
    repo, _, rkey = parse_at_uri(uri)
    actor = handle_or_did or repo
    return f"https://bsky.app/profile/{actor}/post/{rkey}"


def parse_iso_datetime(value: str) -> datetime:
    """Parse an ISO-8601 timestamp string into a timezone-aware datetime."""
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def extract_tags_from_post(record: dict[str, Any]) -> list[str]:
    """Extract normalized tags from Bluesky post facets and text."""
    tags: list[str] = []
    seen: set[str] = set()

    for facet in record.get("facets", []) or []:
        for feature in facet.get("features", []) or []:
            if feature.get("$type") == "app.bsky.richtext.facet#tag":
                raw = feature.get("tag", "")
                norm = normalize_tag(raw)
                if norm and norm not in seen:
                    seen.add(norm)
                    tags.append(norm)

    text = record.get("text", "") or ""
    for match in HASHTAG_RE.finditer(text):
        norm = normalize_tag(match.group(1))
        if norm and norm not in seen:
            seen.add(norm)
            tags.append(norm)

    return tags


def expand_facet_links(record: dict[str, Any]) -> str:
    """Replace truncated link spans in record text with full URIs from facets."""
    text = record.get("text", "") or ""
    facets = record.get("facets") or []
    if not text or not facets:
        return text

    raw = text.encode("utf-8")
    replacements: list[tuple[int, int, bytes]] = []
    for facet in facets:
        idx = facet.get("index") or {}
        start = idx.get("byteStart")
        end = idx.get("byteEnd")
        if not isinstance(start, int) or not isinstance(end, int) or start >= end:
            continue
        for feature in facet.get("features") or []:
            if feature.get("$type") == "app.bsky.richtext.facet#link":
                uri = feature.get("uri", "")
                if uri:
                    replacements.append((start, end, uri.encode("utf-8")))
                    break

    for start, end, uri_bytes in sorted(replacements, key=lambda r: r[0], reverse=True):
        raw = raw[:start] + uri_bytes + raw[end:]

    return raw.decode("utf-8", errors="replace")


def extract_quote_url(post: dict[str, Any]) -> str | None:
    """Extract the quoted post URL if the post embeds a quote record."""
    record = post.get("record", {}) or {}
    embed = record.get("embed") or {}
    embed_type = embed.get("$type", "")

    quoted_uri: str | None = None
    if embed_type == "app.bsky.embed.record":
        quoted_uri = (embed.get("record") or {}).get("uri")
    elif embed_type == "app.bsky.embed.recordWithMedia":
        quoted_uri = ((embed.get("record") or {}).get("record") or {}).get("uri")

    if not quoted_uri:
        return None
    try:
        return at_uri_to_bsky_url(quoted_uri)
    except ValueError:
        return None


def extract_images_from_post(post: dict[str, Any]) -> list[dict[str, str]]:
    """Extract image fullsize URLs and alt texts from a Bluesky post view."""
    embed = post.get("embed") or {}
    embed_type = embed.get("$type", "")
    raw_images: list[dict[str, Any]] = []

    if embed_type == "app.bsky.embed.images#view":
        raw_images = embed.get("images", []) or []
    elif embed_type == "app.bsky.embed.recordWithMedia#view":
        media = embed.get("media") or {}
        if media.get("$type") == "app.bsky.embed.images#view":
            raw_images = media.get("images", []) or []

    results: list[dict[str, str]] = []
    for img in raw_images:
        url = img.get("fullsize") or img.get("thumb") or ""
        if url:
            results.append({"url": url, "alt": img.get("alt", "") or ""})
    return results


def convert_bytes_to_jpeg(image_bytes: bytes, dest_path: Path) -> None:
    """Convert raw image bytes to quality-85 JPEG, compositing alpha onto white."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(BytesIO(image_bytes)) as img:
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[3])
            rgb_img = background
        else:
            rgb_img = img.convert("RGB")
        rgb_img.save(dest_path, format="JPEG", quality=85, optimize=True)


def http_get_json(url: str, timeout: int = 30) -> dict[str, Any]:
    """Fetch JSON from a URL."""
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "oekakimemo-sync/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_get_bytes(url: str, timeout: int = 30) -> bytes:
    """Fetch raw bytes from a URL."""
    req = urllib.request.Request(url, headers={"User-Agent": "oekakimemo-sync/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def load_archive(data_path: Path, actor: str) -> dict[str, Any]:
    """Load and validate existing archive JSON, or initialize a new one."""
    if not data_path.exists():
        return {
            "meta": {
                "schemaVersion": 1,
                "actor": actor,
                "lastSyncedAt": None,
            },
            "threads": [],
        }

    try:
        raw = data_path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("threads"), list) or not isinstance(data.get("meta"), dict):
            raise ValueError("Invalid archive schema")
        return data
    except Exception as exc:
        backup_path = data_path.with_suffix(f".json.bak.{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}")
        shutil.copy2(data_path, backup_path)
        raise RuntimeError(f"Corrupted archive JSON backed up to {backup_path}: {exc}") from exc


def save_archive(data_path: Path, archive: dict[str, Any]) -> None:
    """Validate and atomically write archive JSON."""
    serialized = json.dumps(archive, ensure_ascii=False, indent=2) + "\n"
    # Validate round-trip before writing
    json.loads(serialized)
    data_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = data_path.with_suffix(".json.tmp")
    tmp_path.write_text(serialized, encoding="utf-8")
    tmp_path.replace(data_path)


def collect_author_thread_posts(thread_node: dict[str, Any], actor_did: str) -> list[dict[str, Any]]:
    """Flatten a getPostThread node into a list of posts authored by actor_did."""
    posts: list[dict[str, Any]] = []

    def walk(node: dict[str, Any]) -> None:
        if not isinstance(node, dict):
            return
        post = node.get("post")
        if isinstance(post, dict):
            author = post.get("author") or {}
            if author.get("did") == actor_did or author.get("handle") == actor_did:
                posts.append(post)
        for reply in node.get("replies", []) or []:
            walk(reply)

    walk(thread_node)
    return posts


def aggregate_thread_tags(
    existing_tags: list[str],
    posts: list[dict[str, Any]],
    blacklist: set[str],
) -> list[str]:
    """Aggregate tags from existing thread tags and new post records, excluding blacklist."""
    result: list[str] = []
    seen: set[str] = set()

    for tag in existing_tags:
        norm = normalize_tag(tag)
        if norm and norm not in blacklist and norm not in seen:
            seen.add(norm)
            result.append(norm)

    for post in posts:
        record = post.get("record") or {}
        for tag in extract_tags_from_post(record):
            if tag not in blacklist and tag not in seen:
                seen.add(tag)
                result.append(tag)

    return result


def sync_thread(
    existing_thread: dict[str, Any] | None,
    thread_uri: str,
    api_base: str,
    actor: str,
    images_dir: Path,
    blacklist: set[str],
    fetch_json: Any = http_get_json,
    fetch_bytes: Any = http_get_bytes,
) -> dict[str, Any]:
    """Fetch a thread from Bluesky and append-only merge into existing_thread."""
    _, _, thread_rkey = parse_at_uri(thread_uri)
    url = f"{api_base}/app.bsky.feed.getPostThread?uri={urllib.parse.quote(thread_uri, safe='')}&depth=100&parentHeight=0"

    try:
        resp = fetch_json(url)
        thread_node = resp.get("thread") or {}
        root_post = thread_node.get("post") or {}
        actor_did = (root_post.get("author") or {}).get("did") or actor
        raw_posts = collect_author_thread_posts(thread_node, actor_did)
    except Exception as exc:
        if existing_thread is not None:
            existing_thread["needsRetry"] = True
            return existing_thread
        raise RuntimeError(f"Failed to fetch new thread {thread_uri}: {exc}") from exc

    if existing_thread is None:
        thread_obj: dict[str, Any] = {
            "uri": thread_uri,
            "rkey": thread_rkey,
            "createdAt": (root_post.get("record") or {}).get("createdAt") or root_post.get("indexedAt") or "",
            "tags": [],
            "needsRetry": False,
            "posts": [],
        }
    else:
        thread_obj = existing_thread
        thread_obj["needsRetry"] = False

    existing_posts_by_uri: dict[str, dict[str, Any]] = {
        p["uri"]: p for p in thread_obj.get("posts", [])
    }

    has_image_failure = False
    for post in raw_posts:
        post_uri = post.get("uri", "")
        if not post_uri or post_uri in existing_posts_by_uri:
            continue

        _, _, post_rkey = parse_at_uri(post_uri)
        record = post.get("record") or {}
        author_handle = (post.get("author") or {}).get("handle") or actor
        raw_images = extract_images_from_post(post)
        saved_images: list[dict[str, str]] = []

        for idx, img in enumerate(raw_images):
            rel_path = f"assets/images/{thread_rkey}/{post_rkey}_{idx}.jpg"
            dest_path = images_dir / thread_rkey / f"{post_rkey}_{idx}.jpg"
            if not dest_path.exists():
                try:
                    img_bytes = fetch_bytes(img["url"])
                    convert_bytes_to_jpeg(img_bytes, dest_path)
                except Exception:
                    has_image_failure = True
                    continue
            saved_images.append({"path": rel_path, "alt": img["alt"]})

        new_post = {
            "uri": post_uri,
            "url": at_uri_to_bsky_url(post_uri, author_handle),
            "text": expand_facet_links(record),
            "createdAt": record.get("createdAt") or post.get("indexedAt") or "",
            "quoteUrl": extract_quote_url(post),
            "images": saved_images,
        }
        thread_obj["posts"].append(new_post)
        existing_posts_by_uri[post_uri] = new_post

    if has_image_failure:
        thread_obj["needsRetry"] = True

    thread_obj["posts"].sort(key=lambda p: p.get("createdAt", ""))
    thread_obj["tags"] = aggregate_thread_tags(thread_obj.get("tags", []), raw_posts, blacklist)
    return thread_obj


def discover_new_root_uris(
    actor: str,
    target_tag: str,
    known_uris: set[str],
    last_synced_at: str | None,
    buffer_minutes: int,
    api_base: str,
    fetch_json: Any = http_get_json,
) -> list[str]:
    """Scan getAuthorFeed newest-first for new root posts matching target_tag."""
    cutoff: datetime | None = None
    if last_synced_at:
        cutoff = parse_iso_datetime(last_synced_at) - timedelta(minutes=buffer_minutes)

    new_uris: list[str] = []
    cursor: str | None = None
    norm_target = normalize_tag(target_tag)

    while True:
        params = {"actor": actor, "limit": "50"}
        if cursor:
            params["cursor"] = cursor
        url = f"{api_base}/app.bsky.feed.getAuthorFeed?{urllib.parse.urlencode(params)}"
        resp = fetch_json(url)
        feed = resp.get("feed") or []
        if not feed:
            break

        stop = False
        for item in feed:
            if item.get("reason"):
                # Exclude reposts
                continue
            post = item.get("post") or {}
            uri = post.get("uri", "")
            if not uri:
                continue
            if uri in known_uris:
                stop = True
                break

            record = post.get("record") or {}
            created_at_str = record.get("createdAt") or post.get("indexedAt")
            if cutoff and created_at_str:
                if parse_iso_datetime(created_at_str) < cutoff:
                    stop = True
                    break

            tags = extract_tags_from_post(record)
            if norm_target not in tags:
                continue

            reply = record.get("reply")
            if reply:
                root_uri = ((reply.get("root") or {}).get("uri") or "").strip()
                if not root_uri:
                    continue
                author_did = (post.get("author") or {}).get("did") or ""
                root_did, _, _ = parse_at_uri(root_uri)
                if author_did and root_did != author_did:
                    continue
                target_uri = root_uri
            else:
                target_uri = uri

            if target_uri not in known_uris and target_uri not in new_uris:
                new_uris.append(target_uri)

        if stop:
            break
        cursor = resp.get("cursor")
        if not cursor:
            break

    return new_uris


def run_sync() -> int:
    actor = os.environ.get("BSKY_ACTOR", "").strip()
    target_tag = os.environ.get("BSKY_TARGET_TAG", "").strip()
    if not actor or not target_tag:
        print("Error: BSKY_ACTOR and BSKY_TARGET_TAG environment variables are required.", file=sys.stderr)
        return 1

    blacklist_raw = os.environ.get("BSKY_TAG_BLACKLIST", "")
    blacklist = {normalize_tag(t) for t in blacklist_raw.split(",") if normalize_tag(t)}
    recent_count = int(os.environ.get("BSKY_RECENT_THREADS_COUNT", DEFAULT_RECENT_THREADS))
    buffer_minutes = int(os.environ.get("BSKY_SYNC_BUFFER_MINUTES", DEFAULT_SYNC_BUFFER_MINUTES))
    data_path = Path(os.environ.get("DATA_PATH", DEFAULT_DATA_PATH))
    images_dir = Path(os.environ.get("IMAGES_DIR", DEFAULT_IMAGES_DIR))
    api_base = os.environ.get("BSKY_API_BASE", DEFAULT_API_BASE).rstrip("/")

    archive = load_archive(data_path, actor)
    archive["meta"]["actor"] = actor
    threads_by_uri: dict[str, dict[str, Any]] = {t["uri"]: t for t in archive["threads"]}

    new_uris = discover_new_root_uris(
        actor=actor,
        target_tag=target_tag,
        known_uris=set(threads_by_uri.keys()),
        last_synced_at=archive["meta"].get("lastSyncedAt"),
        buffer_minutes=buffer_minutes,
        api_base=api_base,
    )

    for uri in new_uris:
        try:
            thread_obj = sync_thread(
                existing_thread=None,
                thread_uri=uri,
                api_base=api_base,
                actor=actor,
                images_dir=images_dir,
                blacklist=blacklist,
            )
            threads_by_uri[uri] = thread_obj
        except Exception as exc:
            print(f"Warning: failed to sync new thread {uri}: {exc}", file=sys.stderr)

    # Re-fetch recent N threads + any thread with needsRetry=True
    sorted_existing = sorted(
        archive["threads"],
        key=lambda t: t.get("createdAt", ""),
        reverse=True,
    )
    retry_uris = {t["uri"] for t in sorted_existing[:recent_count]}
    retry_uris.update(t["uri"] for t in sorted_existing if t.get("needsRetry"))

    for uri in retry_uris:
        if uri in threads_by_uri:
            threads_by_uri[uri] = sync_thread(
                existing_thread=threads_by_uri[uri],
                thread_uri=uri,
                api_base=api_base,
                actor=actor,
                images_dir=images_dir,
                blacklist=blacklist,
            )

    archive["threads"] = sorted(
        threads_by_uri.values(),
        key=lambda t: t.get("createdAt", ""),
        reverse=True,
    )
    archive["meta"]["lastSyncedAt"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    save_archive(data_path, archive)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_sync())
