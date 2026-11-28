"""
Scheduled events and official releases that move the Australian dollar.

Calendar
--------
- The RBA's own board meeting schedule page, for policy decisions a year or
  more ahead. Decisions are announced at 14:30 Sydney time on the second day
  of a two-day meeting.
- The Forex Factory weekly feed (nfs.faireconomy.media), for everything else:
  CPI, jobs, PMIs, Fed decisions, Chinese data, with an impact rating and the
  consensus forecast. It only publishes the current week (next week's file
  404s until late in the week), so it is polled daily and the table keeps
  what it has seen.

Releases
--------
RSS from the RBA (media releases, speeches, Statement on Monetary Policy) and
the Federal Reserve (monetary policy press releases). The RBA feeds carry only
their latest item, so they are polled daily and accumulate here too.

Parsers are pure and tested; fetching goes through the gateway limiter.
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from .sources import SourceError, _guarded_get

SYDNEY = ZoneInfo("Australia/Sydney")

FF_WEEK_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
RBA_SCHEDULE_URL = "https://www.rba.gov.au/schedules-events/board-meeting-schedules.html"

FEEDS = {
    "rba-media": ("rba", "https://www.rba.gov.au/rss/rss-cb-media-releases.xml"),
    "rba-speeches": ("rba", "https://www.rba.gov.au/rss/rss-cb-speeches.xml"),
    "rba-smp": ("rba", "https://www.rba.gov.au/rss/rss-cb-smp.xml"),
    "fed-monetary": ("fed", "https://www.federalreserve.gov/feeds/press_monetary.xml"),
}

# Which Forex Factory events to keep. AUD/CNY is driven by the AUD/USD leg, so
# Australian and US events matter most; Chinese data matters through iron ore
# and the yuan fixing.
KEEP_IMPACT = {
    "AUD": {"High", "Medium"},
    "USD": {"High"},
    "CNY": {"High", "Medium", "Low"},
}

MONTHS = {m: i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"], start=1)}


@dataclass
class Event:
    source: str
    country: str
    title: str
    at: datetime          # tz-aware
    impact: str           # High | Medium | Low | Holiday
    forecast: Optional[str] = None
    previous: Optional[str] = None


@dataclass
class Headline:
    source: str
    url: str
    title: str
    published_at: datetime
    summary: Optional[str] = None


# ----------------------------------------------------------------------
# Parsers
# ----------------------------------------------------------------------

def parse_ff_week(payload: List[Dict]) -> List[Event]:
    out = []
    for rec in payload:
        country = rec.get("country", "")
        impact = rec.get("impact", "")
        if impact not in KEEP_IMPACT.get(country, set()):
            continue
        try:
            at = datetime.fromisoformat(rec["date"])
        except (KeyError, ValueError):
            continue
        out.append(Event(
            source="forexfactory",
            country=country,
            title=html.unescape(rec.get("title", "")).strip(),
            at=at,
            impact=impact,
            forecast=rec.get("forecast") or None,
            previous=rec.get("previous") or None,
        ))
    return out


_TABLE_RE = re.compile(r"<table.*?</table>", re.S | re.I)
_CAPTION_YEAR_RE = re.compile(r"<caption[^>]*>.*?(20\d{2}).*?</caption>", re.S | re.I)
_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
_DAYS_RE = re.compile(r"(\d{1,2})(?:\s*[–-]\s*(\d{1,2}))?\s+([A-Z][a-z]+)")


def parse_rba_schedule(page: str) -> List[Event]:
    """
    Policy decision dates from the RBA's board meeting schedule tables.

    The first data column is the Monetary Policy Board ("2–3 February"); the
    decision is announced on the last day of the meeting at 14:30 Sydney.
    """
    out = []
    for table in _TABLE_RE.findall(page):
        m = _CAPTION_YEAR_RE.search(table)
        if not m or "Board meeting" not in table:
            continue
        year = int(m.group(1))
        for row in _ROW_RE.findall(table):
            cells = _TD_RE.findall(row)
            if not cells:
                continue
            text = html.unescape(re.sub(r"<[^>]+>", "", cells[0])).strip()
            dm = _DAYS_RE.search(text)
            if not dm or dm.group(3) not in MONTHS:
                continue
            day = int(dm.group(2) or dm.group(1))
            at = datetime.combine(date(year, MONTHS[dm.group(3)], day), time(14, 30), tzinfo=SYDNEY)
            out.append(Event(source="rba", country="AUD", title="RBA 利率决议", at=at, impact="High"))
    if not out:
        raise SourceError("rba: no meeting dates found; the schedule page layout changed")
    return out


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(el: ET.Element, name: str) -> Optional[str]:
    for c in el:
        if _local(c.tag) == name and c.text:
            return c.text.strip()
    return None


def _parse_date(raw: str) -> Optional[datetime]:
    raw = raw.strip()
    try:
        return parsedate_to_datetime(raw)      # RSS 2.0: RFC 822
    except (TypeError, ValueError):
        pass
    try:
        # RSS 1.0 dc:date, e.g. 2026-11-06T10:45+11:00
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def parse_feed(xml_text: str, source: str) -> List[Headline]:
    """RSS 2.0 or RSS 1.0 (RDF), namespace-agnostic."""
    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError as exc:
        raise SourceError(f"{source}: feed is not XML ({exc})")
    out = []
    for item in root.iter():
        if _local(item.tag) != "item":
            continue
        title = _child_text(item, "title")
        link = _child_text(item, "link")
        when = _child_text(item, "pubDate") or _child_text(item, "date")
        if not (title and link and when):
            continue
        published = _parse_date(when)
        if published is None:
            continue
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        summary = _child_text(item, "description")
        if summary:
            summary = html.unescape(re.sub(r"<[^>]+>", "", summary)).strip()[:500]
        out.append(Headline(source=source, url=link, title=html.unescape(title), published_at=published,
                            summary=summary if summary and summary != title else None))
    return out


# ----------------------------------------------------------------------
# Fetchers
# ----------------------------------------------------------------------

def fetch_ff_week() -> List[Event]:
    resp = _guarded_get("faireconomy", FF_WEEK_URL)
    return parse_ff_week(resp.json())


def fetch_rba_schedule() -> List[Event]:
    resp = _guarded_get("rba", RBA_SCHEDULE_URL)
    resp.encoding = "utf-8"
    return parse_rba_schedule(resp.text)


def fetch_feed(name: str) -> List[Headline]:
    provider, url = FEEDS[name]
    resp = _guarded_get(provider, url)
    return parse_feed(resp.content.decode("utf-8", errors="replace"), name)
