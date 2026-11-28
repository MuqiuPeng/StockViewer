"""
Daily FX job: refresh, evaluate, notify.

    cd apps/data-service && ../../python-venv/bin/python -m app.fx.daily

Runs without the HTTP service or the web app — only Postgres has to be up —
so a scheduler can call it on a machine where the rest of the stack is
stopped. Prints the result as JSON for the scheduler's log and, on macOS,
posts a notification: the day's fixing and percentile, plus any alert that
fired for the first time.

Exit codes: 0 done, 2 database unavailable, 1 anything else.
"""
from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from . import service
from .store import DatabaseUnavailable

logger = logging.getLogger(__name__)


def _applescript_string(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def notify(title: str, subtitle: str, body: str) -> None:
    """Post a macOS notification. A no-op elsewhere."""
    if sys.platform != "darwin":
        return
    script = (
        f"display notification {_applescript_string(body)} "
        f"with title {_applescript_string(title)} "
        f"subtitle {_applescript_string(subtitle)}"
    )
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=10)
    except Exception as exc:  # a missing notification must not fail the job
        logger.warning("Could not post notification: %s", exc)


COUNTRY_LABEL = {"AUD": "澳", "USD": "美", "CNY": "中"}


def describe_events(events: List[Dict[str, Any]], limit: int = 3) -> Optional[str]:
    """'即将公布：周四 11:30 澳 Employment Change；…' in the machine's local time."""
    if not events:
        return None
    weekdays = "一二三四五六日"
    parts = []
    for e in events[:limit]:
        at = datetime.fromisoformat(e["at"]).astimezone()
        parts.append(f"周{weekdays[at.weekday()]} {at:%H:%M} {COUNTRY_LABEL.get(e['country'], e['country'])} {e['title']}")
    more = f" 等 {len(events)} 项" if len(events) > limit else ""
    return "即将公布：" + "；".join(parts) + more


def compose(summary: Dict[str, Any], new_alerts: List[Dict[str, Any]],
            upcoming: Optional[List[Dict[str, Any]]] = None) -> Tuple[str, str, str]:
    stats = summary["stats"]
    pair = summary["pair"]
    if stats.get("empty"):
        return (f"{pair} 汇率监控", "还没有数据", "首次运行回填失败，请查看日志")

    last = stats["last"]
    day = stats["changes"].get("1d")
    pct_1y = stats["windows"]["1y"]["percentile"]
    title = f"{pair} {last:.4f}"
    subtitle_parts = [f"{stats['last_date']} 中间价"]
    if day is not None:
        subtitle_parts.append(f"日变动 {day:+.2f}%")
    subtitle_parts.append(f"1年分位 {pct_1y:.0f}%")
    subtitle = " · ".join(subtitle_parts)

    body_parts: List[str] = [a["message"] for a in new_alerts]
    bank: Optional[Dict[str, Any]] = summary.get("bank")
    if bank and bank.get("spot_sell"):
        body_parts.append(f"中行现汇卖出 {bank['spot_sell']:.4f} / 买入 {bank['spot_buy']:.4f}")
    if not new_alerts:
        body_parts.insert(0, "今日无提醒")
    upcoming_line = describe_events(upcoming or [])
    if upcoming_line:
        body_parts.append(upcoming_line)
    return title, subtitle, "；".join(body_parts)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--pair", default="AUD/CNY")
    parser.add_argument("--no-notify", action="store_true", help="print only")
    parser.add_argument(
        "--only-alerts", action="store_true",
        help="notify only when an alert fires (default: every run)",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    try:
        result = service.refresh(args.pair, wait_for_quota=True)
        summary = service.summary(args.pair, include_series=False)
        upcoming = service.upcoming_important(hours=36)
    except DatabaseUnavailable as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        if not args.no_notify:
            notify(f"{args.pair} 汇率监控", "没有更新", f"数据库不可用：{exc}")
        return 2
    except Exception as exc:
        logger.exception("FX daily job failed")
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        if not args.no_notify:
            notify(f"{args.pair} 汇率监控", "运行出错", str(exc)[:200])
        return 1

    title, subtitle, body = compose(summary, result["new_alerts"], upcoming)
    if result["errors"]:
        body = body + "；" + "；".join(result["errors"])

    send = not args.no_notify and (not args.only_alerts or bool(result["new_alerts"]) or bool(result["errors"]))
    print(json.dumps({"ok": True, "refresh": result, "notification": [title, subtitle, body], "notified": send},
                     ensure_ascii=False, default=str))

    if send:
        notify(title, subtitle, body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
