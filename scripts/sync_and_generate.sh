#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${BSKY_ACTOR:-}" || -z "${BSKY_TARGET_TAG:-}" ]]; then
  echo "Usage: BSKY_ACTOR=<handle.bsky.social> BSKY_TARGET_TAG=<tag> [BSKY_TAG_BLACKLIST=<tag1,tag2>] $0" >&2
  exit 1
fi

python3 scripts/sync_bluesky.py
python3 scripts/generate_hugo_content.py
