"""
The weekly brief's two ends: the data it is written from, and where it is kept.

    cd apps/data-service
    ../../python-venv/bin/python -m app.fx.brief context            # JSON on stdout
    ../../python-venv/bin/python -m app.fx.brief save --file brief.md --title "…"

The writing itself happens elsewhere — a person, or a scheduled Claude run
that adds news it searched for — because summarising a week of central-bank
statements and market commentary is the part a template cannot do. This
module only supplies the numbers and stores the result, so a brief written
by any means lands in the same table and shows on the /fx page.

Needs only Postgres, like the daily job.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import List, Optional

from . import service, store
from .events import SYDNEY
from .pairs import get_pair


def default_week_start(today: Optional[date] = None) -> date:
    """The Monday the brief looks ahead to: this week's, or next week's from Saturday on."""
    today = today or datetime.now(SYDNEY).date()
    monday = today - timedelta(days=today.weekday())
    return monday + timedelta(days=7) if today.weekday() >= 5 else monday


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.fx.brief")
    sub = parser.add_subparsers(dest="cmd", required=True)

    ctx = sub.add_parser("context", help="print the data a brief is written from")
    ctx.add_argument("--pair", default="AUD/CNY")
    ctx.add_argument("--refresh", action="store_true", help="refresh all sources first")

    save = sub.add_parser("save", help="store a brief written in Markdown")
    save.add_argument("--pair", default="AUD/CNY")
    save.add_argument("--file", required=True, help="Markdown file, or - for stdin")
    save.add_argument("--title", required=True)
    save.add_argument("--week-start", help="YYYY-MM-DD, a Monday (default: the week ahead)")
    save.add_argument("--author", default="claude")

    args = parser.parse_args(argv)

    if args.cmd == "context":
        if args.refresh:
            result = service.refresh(args.pair, wait_for_quota=True)
            if result["errors"]:
                print("refresh errors: " + "; ".join(result["errors"]), file=sys.stderr)
        json.dump(service.context(args.pair), sys.stdout, ensure_ascii=False, indent=1, default=str)
        print()
        return 0

    spec = get_pair(args.pair)
    body = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
    if not body.strip():
        print("empty brief; nothing saved", file=sys.stderr)
        return 1
    week = date.fromisoformat(args.week_start) if args.week_start else default_week_start()
    if week.weekday() != 0:
        print(f"--week-start {week} is not a Monday", file=sys.stderr)
        return 1
    with service._db() as conn:
        store.save_report(conn, spec.pair, week, args.title.strip(), body, args.author)
    print(f"saved brief for {spec.pair}, week of {week}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
