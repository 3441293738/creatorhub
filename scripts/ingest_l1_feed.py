#!/usr/bin/env python3
"""Idempotently ingest a Baixiaosheng JSONL feed into the unified L1 tables."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import get_session, init_db
from app.services.l1_ingest import sync_feed

DEFAULT_FEED = "/Users/zone/.local/share/personal-digest/wangpo-l1-feed.jsonl"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hub-db", required=True)
    parser.add_argument("--feed", default=DEFAULT_FEED)
    parser.add_argument("--pool-key", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.dry_run:
        rows = [json.loads(line) for line in Path(args.feed).read_text(encoding="utf-8").splitlines() if line.strip()]
        if args.pool_key:
            rows = [row for row in rows if row.get("pool_key") == args.pool_key]
        print(json.dumps({"ok": True, "mode": "dry-run", "items": len(rows), "feed": args.feed}, ensure_ascii=False))
        return 0
    init_db(args.hub_db)
    with get_session() as session:
        result = sync_feed(session, args.feed, pool_key=args.pool_key)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
