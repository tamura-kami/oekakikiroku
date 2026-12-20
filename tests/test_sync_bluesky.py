import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from PIL import Image

from scripts.sync_bluesky import (
    aggregate_thread_tags,
    convert_bytes_to_jpeg,
    discover_new_root_uris,
    extract_quote_url,
    extract_tags_from_post,
    load_archive,
    normalize_tag,
    sync_thread,
)


def make_png_bytes(rgba: tuple[int, int, int, int]) -> bytes:
    buf = BytesIO()
    img = Image.new("RGBA", (4, 4), rgba)
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestSyncBluesky(unittest.TestCase):
    def test_normalize_tag(self) -> None:
        self.assertEqual(normalize_tag(" #おえかききろく "), "おえかききろく")
        self.assertEqual(normalize_tag("＃クロッキー"), "クロッキー")

    def test_extract_tags_from_post(self) -> None:
        record = {
            "text": "今日の練習 ＃クロッキー",
            "facets": [
                {
                    "features": [
                        {"$type": "app.bsky.richtext.facet#tag", "tag": "おえかききろく"}
                    ]
                }
            ],
        }
        self.assertEqual(extract_tags_from_post(record), ["おえかききろく", "クロッキー"])

    def test_extract_quote_url(self) -> None:
        post = {
            "record": {
                "embed": {
                    "$type": "app.bsky.embed.record",
                    "record": {"uri": "at://did:plc:abc/app.bsky.feed.post/xyz"},
                }
            }
        }
        self.assertEqual(
            extract_quote_url(post),
            "https://bsky.app/profile/did:plc:abc/post/xyz",
        )

    def test_convert_bytes_to_jpeg_alpha_white_bg(self) -> None:
        transparent_png = make_png_bytes((0, 0, 0, 0))
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "out.jpg"
            convert_bytes_to_jpeg(transparent_png, dest)
            self.assertTrue(dest.exists())
            with Image.open(dest) as out:
                self.assertEqual(out.format, "JPEG")
                self.assertEqual(out.mode, "RGB")
                # Transparent pixel composited on white should be near (255, 255, 255)
                r, g, b = out.getpixel((0, 0))
                self.assertGreater(r, 250)
                self.assertGreater(g, 250)
                self.assertGreater(b, 250)

    def test_aggregate_thread_tags_with_blacklist(self) -> None:
        posts = [
            {"record": {"text": "#おえかききろく #模写", "facets": []}},
        ]
        tags = aggregate_thread_tags(["クロッキー", "おえかききろく"], posts, {"おえかききろく"})
        self.assertEqual(tags, ["クロッキー", "模写"])

    def test_discover_new_root_uris_filters_and_stops(self) -> None:
        feed_pages = {
            "https://api/app.bsky.feed.getAuthorFeed?actor=me.bsky.social&limit=50": {
                "feed": [
                    # Repost -> excluded
                    {
                        "reason": {"$type": "app.bsky.feed.defs#reasonRepost"},
                        "post": {"uri": "at://did:plc:other/app.bsky.feed.post/1", "record": {"text": "#おえかききろく"}},
                    },
                    # Reply to other -> excluded
                    {
                        "post": {
                            "uri": "at://did:plc:me/app.bsky.feed.post/2",
                            "record": {"text": "#おえかききろく", "reply": {"parent": {}}, "createdAt": "2026-12-19T04:00:00Z"},
                        }
                    },
                    # Valid new root
                    {
                        "post": {
                            "uri": "at://did:plc:me/app.bsky.feed.post/3",
                            "record": {"text": "#おえかききろく", "createdAt": "2026-12-19T03:00:00Z"},
                        }
                    },
                    # Known URI -> stops scan
                    {
                        "post": {
                            "uri": "at://did:plc:me/app.bsky.feed.post/known",
                            "record": {"text": "#おえかききろく", "createdAt": "2026-12-19T02:00:00Z"},
                        }
                    },
                ]
            }
        }
        uris = discover_new_root_uris(
            actor="me.bsky.social",
            target_tag="#おえかききろく",
            known_uris={"at://did:plc:me/app.bsky.feed.post/known"},
            last_synced_at="2026-12-19T02:30:00Z",
            buffer_minutes=60,
            api_base="https://api",
            fetch_json=lambda url: feed_pages[url],
        )
        self.assertEqual(uris, ["at://did:plc:me/app.bsky.feed.post/3"])

    def test_sync_thread_append_only_merge(self) -> None:
        existing = {
            "uri": "at://did:plc:me/app.bsky.feed.post/root1",
            "rkey": "root1",
            "createdAt": "2026-12-19T01:00:00Z",
            "tags": ["既存タグ"],
            "needsRetry": False,
            "posts": [
                {
                    "uri": "at://did:plc:me/app.bsky.feed.post/root1",
                    "url": "https://bsky.app/profile/me.bsky.social/post/root1",
                    "text": "元の本文",
                    "createdAt": "2026-12-19T01:00:00Z",
                    "quoteUrl": None,
                    "images": [],
                }
            ],
        }
        thread_resp = {
            "thread": {
                "post": {
                    "uri": "at://did:plc:me/app.bsky.feed.post/root1",
                    "author": {"did": "did:plc:me", "handle": "me.bsky.social"},
                    "record": {"text": "編集後", "createdAt": "2026-12-19T01:00:00Z"},
                },
                "replies": [
                    {
                        "post": {
                            "uri": "at://did:plc:me/app.bsky.feed.post/reply1",
                            "author": {"did": "did:plc:me", "handle": "me.bsky.social"},
                            "record": {"text": "追記 #線画", "createdAt": "2026-12-19T01:10:00Z"},
                        },
                        "replies": [],
                    }
                ],
            }
        }
        with tempfile.TemporaryDirectory() as tmp:
            merged = sync_thread(
                existing_thread=existing,
                thread_uri="at://did:plc:me/app.bsky.feed.post/root1",
                api_base="https://api",
                actor="me.bsky.social",
                images_dir=Path(tmp),
                blacklist={"おえかききろく"},
                fetch_json=lambda _url: thread_resp,
                fetch_bytes=lambda _url: b"",
            )
            self.assertEqual(len(merged["posts"]), 2)
            # Existing post text must not be overwritten
            self.assertEqual(merged["posts"][0]["text"], "元の本文")
            self.assertEqual(merged["posts"][1]["text"], "追記 #線画")
            self.assertEqual(merged["tags"], ["既存タグ", "線画"])

    def test_load_archive_corrupted_creates_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "archive.json"
            path.write_text("{broken json", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                load_archive(path, "me.bsky.social")
            backups = list(Path(tmp).glob("archive.json.bak.*"))
            self.assertEqual(len(backups), 1)

    def test_discover_new_root_uris_from_self_reply(self) -> None:
        feed_resp = {
            "feed": [
                {
                    # Self-reply with target tag -> should pick root URI
                    "post": {
                        "uri": "at://did:plc:me/app.bsky.feed.post/reply1",
                        "author": {"did": "did:plc:me"},
                        "record": {
                            "text": "タグ付け忘れ #おえかききろく",
                            "createdAt": "2026-03-10T10:05:00Z",
                            "reply": {
                                "root": {"uri": "at://did:plc:me/app.bsky.feed.post/root1"},
                                "parent": {"uri": "at://did:plc:me/app.bsky.feed.post/root1"},
                            },
                        },
                    }
                },
                {
                    # Reply to someone else with target tag -> should be excluded
                    "post": {
                        "uri": "at://did:plc:me/app.bsky.feed.post/reply_other",
                        "author": {"did": "did:plc:me"},
                        "record": {
                            "text": "他人の投稿への返信 #おえかききろく",
                            "createdAt": "2026-03-10T10:04:00Z",
                            "reply": {
                                "root": {"uri": "at://did:plc:other/app.bsky.feed.post/other_root"},
                                "parent": {"uri": "at://did:plc:other/app.bsky.feed.post/other_root"},
                            },
                        },
                    }
                },
                {
                    # Self-reply to already-known root -> should not be added again
                    "post": {
                        "uri": "at://did:plc:me/app.bsky.feed.post/reply_known",
                        "author": {"did": "did:plc:me"},
                        "record": {
                            "text": "既知ルートへの返信 #おえかききろく",
                            "createdAt": "2026-03-10T10:03:00Z",
                            "reply": {
                                "root": {"uri": "at://did:plc:me/app.bsky.feed.post/known_root"},
                                "parent": {"uri": "at://did:plc:me/app.bsky.feed.post/known_root"},
                            },
                        },
                    }
                },
            ]
        }
        uris = discover_new_root_uris(
            actor="me.bsky.social",
            target_tag="おえかききろく",
            known_uris={"at://did:plc:me/app.bsky.feed.post/known_root"},
            last_synced_at=None,
            buffer_minutes=10,
            api_base="https://public.api.bsky.app/xrpc",
            fetch_json=lambda _url: feed_resp,
        )
        self.assertEqual(uris, ["at://did:plc:me/app.bsky.feed.post/root1"])


if __name__ == "__main__":
    unittest.main()
