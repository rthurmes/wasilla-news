#!/usr/bin/env python3
"""Build a single static page of Wasilla / Mat-Su news.

Pulls RSS feeds, the Alaska State Troopers daily dispatch, Mat-Su Borough
press releases, National Weather Service alerts, and (optionally) Alaska 511
road events, then writes site/index.html.

Every source is fetched independently: if one fails, the rest still build.
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import feedparser
import requests
from bs4 import BeautifulSoup

AK = ZoneInfo("America/Anchorage")
NOW = datetime.now(timezone.utc)
KEEP_DAYS = 14
DOMAIN = os.environ.get("SITE_DOMAIN", "beanseverywhere.com")
OUT = Path(__file__).parent / "site"
UA = "Mozilla/5.0 (personal Mat-Su news reader)"

# Wasilla is the center point for weather alerts and for the 511 radius.
WASILLA = (61.5814, -149.4394)

# Words that mark a statewide story as Mat-Su news. Ambiguous names
# (Houston, Willow, Butte) are left out here because statewide feeds also
# carry Texas news and the North Slope "Willow" oil project.
MATSU_TERMS = [
    "Wasilla", "Palmer", "Mat-Su", "Matanuska", "Susitna", "Big Lake",
    "Talkeetna", "Sutton", "Chickaloon", "Knik", "Meadow Lakes",
    "Trapper Creek", "Point MacKenzie", "Port MacKenzie", "Hatcher Pass",
    "Skwentna", "Lazy Mountain", "Farm Loop", "Glacier View", "Petersville",
    "Houston, Alaska", "Willow, Alaska", "Colony High", "Skeetawk",
    "Independence Mine", "MEA ", "Matanuska Electric", "Parks Highway",
]
# Trooper dispatch "Location" values are short town names, so a broader list
# is safe there.
TROOPER_PLACES = MATSU_TERMS + [
    "Houston", "Willow", "Butte", "Fishhook", "Gateway", "Tanaina",
    "Knik-Fairview", "Glennallen-Sutton", "Caswell", "Montana Creek",
    "Chase", "Lake Louise", "Eureka", "Palmer-Wasilla",
]

def _rx(words):
    return re.compile(r"\b(" + "|".join(re.escape(w.strip()) for w in words) + r")\b", re.I)

MATSU_RX = _rx(MATSU_TERMS)
TROOPER_RX = _rx(TROOPER_PLACES)

# Categories shown as filter buttons on the page.
CATS = {
    "news": "News",
    "safety": "Police & Troopers",
    "roads": "Roads & Weather",
    "gov": "Government",
    "events": "Events",
}

# RSS sources: (name, url, category, filter_to_matsu)
FEEDS = [
    ("Mat-Su Sentinel", "https://www.matsusentinel.com/rss/", "news", False),
    ("KTNA", "https://ktna.org/rss/", "news", False),
    ("Anchorage Daily News", "https://www.adn.com/arc/outboundfeeds/rss/category/alaska-news/mat-su/?outputType=xml", "news", False),
    ("KTUU", "https://www.alaskasnewssource.com/arc/outboundfeeds/rss/?outputType=xml", "news", True),
    ("City of Wasilla", "https://www.cityofwasilla.gov/RSSFeed.aspx?ModID=1&CID=All-newsflash.xml", "gov", False),
    ("City of Wasilla alert", "https://www.cityofwasilla.gov/RSSFeed.aspx?ModID=63&CID=All-0", "roads", False),
    ("Wasilla events", "https://www.cityofwasilla.gov/RSSFeed.aspx?ModID=58&CID=All-calendar.xml", "events", False),
]


@dataclass
class Item:
    title: str
    url: str
    source: str
    cat: str
    when: datetime | None = None
    summary: str = ""
    meta: str = ""          # small extra line, e.g. "Wasilla · DUI"
    sort_key: float = field(default=0.0)


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def get(url: str, **kw) -> requests.Response:
    r = requests.get(url, headers={"User-Agent": UA}, timeout=30, **kw)
    r.raise_for_status()
    return r


def clean(text: str, limit: int = 320) -> str:
    text = BeautifulSoup(text or "", "html.parser").get_text(" ")
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


# ---------------------------------------------------------------- sources

def from_feeds() -> list[Item]:
    items: list[Item] = []
    for name, url, cat, must_match in FEEDS:
        try:
            resp = get(url)
            parsed = feedparser.parse(resp.content)
            if not parsed.entries:
                log(f"     {name}: no entries (HTTP {resp.status_code}, "
                    f"{resp.headers.get('content-type')}, {len(resp.content)} bytes)")
            n = 0
            for e in parsed.entries:
                title = clean(e.get("title", ""), 200)
                summary = clean(e.get("summary", ""))
                if must_match and not MATSU_RX.search(f"{title} {summary}"):
                    continue
                t = e.get("published_parsed") or e.get("updated_parsed")
                when = datetime.fromtimestamp(time.mktime(t), timezone.utc) if t else None
                meta = ""
                if cat == "events":
                    # City calendar: use the event's own date, not its posting date.
                    dates = (e.get("calendarevent_eventdates") or "").strip()
                    times = (e.get("calendarevent_eventtimes") or "").strip()
                    found = re.findall(r"[A-Z][a-z]+ \d{1,2}, \d{4}", dates)
                    if not found:
                        continue
                    when = datetime.strptime(found[0], "%B %d, %Y").replace(tzinfo=AK)
                    end = datetime.strptime(found[-1], "%B %d, %Y").replace(tzinfo=AK)
                    meta = dates + (f" · {times}" if times and times != "12:00 AM - 11:59 PM" else "")
                    summary = ""
                it = Item(title, e.get("link", url), name, cat, when, summary, meta)
                if cat == "events":
                    it.sort_key = end.timestamp()  # last day of the event
                items.append(it)
                n += 1
            log(f"ok   {name}: {n}")
        except Exception as ex:  # one broken source must not stop the build
            log(f"FAIL {name}: {ex}")
    return items


def from_troopers(days: int = 7) -> list[Item]:
    """Alaska State Troopers daily dispatch, kept to Mat-Su locations."""
    base = "https://dailydispatch.dps.alaska.gov"
    items: list[Item] = []
    try:
        for d in range(days):
            day = (NOW.astimezone(AK) - timedelta(days=d)).date()
            url = f"{base}/Home/Display?dateReceived={day.month}/{day.day}/{day.year} 12:00:00 AM"
            soup = BeautifulSoup(get(url).text, "html.parser")
            for li in soup.select("li.dispatch"):
                attrs = {}
                for a in li.select(".attribute"):
                    label = a.find("span")
                    if not label:
                        continue
                    key = label.get_text(strip=True).rstrip(":")
                    label.extract()
                    attrs[key] = re.sub(r"\s+", " ", a.get_text(" ")).strip()
                loc = attrs.get("Location", "")
                if not TROOPER_RX.search(loc):
                    continue
                incident = (li.find("h4").get_text(strip=True) if li.find("h4") else "")
                kind = attrs.get("Type", "Incident")
                text = attrs.get("Dispatch Text", "")
                posted = li.find("small")
                when = None
                m = re.search(r"Posted on (\S+ \S+ [AP]M)", posted.get_text() if posted else "")
                if m:
                    when = datetime.strptime(m.group(1), "%m/%d/%Y %I:%M:%S %p").replace(tzinfo=AK)
                link = li.select_one('a[href*="DisplayIncident"]')
                items.append(Item(
                    title=f"{kind} — {loc}",
                    url=urljoin(base, link["href"]) if link else url,
                    source="State Troopers",
                    cat="safety",
                    when=when or datetime.combine(day, datetime.min.time(), AK),
                    summary=clean(text, 600),
                    meta=incident,
                ))
        log(f"ok   State Troopers: {len(items)}")
    except Exception as ex:
        log(f"FAIL State Troopers: {ex}")
    if not items:
        # The dispatch site doesn't always answer automated requests, so fall
        # back to a link to today's report.
        items.append(Item(
            title="Today's Alaska State Troopers daily dispatch",
            url=base + "/",
            source="State Troopers",
            cat="safety",
            when=NOW,
            summary="Open the daily report and look under B Detachment for Mat-Su incidents.",
        ))
    return items


def from_borough() -> list[Item]:
    """Mat-Su Borough press releases (no working RSS, so read the page)."""
    url = "https://matsugov.us/news"
    items: list[Item] = []
    try:
        soup = BeautifulSoup(get(url).text, "html.parser")
        for h4 in soup.select("h4"):
            a = h4.find("a", href=re.compile(r"/news/."))
            if not a:
                continue
            box = h4.parent.get_text(" ")
            m = re.search(r"([A-Z][a-z]+ \d{1,2} \d{4}, \d{1,2}:\d{2} [ap]m)", box)
            when = datetime.strptime(m.group(1), "%B %d %Y, %I:%M %p").replace(tzinfo=AK) if m else None
            items.append(Item(clean(a.get_text(), 200), urljoin(url, a["href"]), "Mat-Su Borough", "gov", when))
        log(f"ok   Mat-Su Borough: {len(items)}")
    except Exception as ex:
        log(f"FAIL Mat-Su Borough: {ex}")
    return items


def from_weather() -> tuple[list[Item], list[Item]]:
    """Active National Weather Service alerts for Wasilla. Returns (banner, items)."""
    url = f"https://api.weather.gov/alerts/active?point={WASILLA[0]},{WASILLA[1]}"
    banner: list[Item] = []
    try:
        data = get(url, params=None).json()
        for f in data.get("features", []):
            p = f["properties"]
            when = datetime.fromisoformat(p["sent"]) if p.get("sent") else None
            ends = p.get("ends") or p.get("expires")
            meta = ""
            if ends:
                meta = "Until " + datetime.fromisoformat(ends).astimezone(AK).strftime("%a %b %-d, %-I:%M %p")
            banner.append(Item(p.get("headline") or p.get("event", "Weather alert"),
                               "https://forecast.weather.gov/MapClick.php?lat=61.5814&lon=-149.4394",
                               "Weather Service", "roads", when, clean(p.get("description", ""), 500), meta))
        log(f"ok   Weather Service: {len(banner)}")
    except Exception as ex:
        log(f"FAIL Weather Service: {ex}")
    return banner, list(banner)


def from_511(radius_km: float = 80) -> tuple[list[Item], list[Item]]:
    """Alaska 511 road events near Wasilla. Needs a free key in ALASKA511_KEY."""
    key = os.environ.get("ALASKA511_KEY")
    if not key:
        log("skip Alaska 511: no ALASKA511_KEY set")
        return [], []
    from math import asin, cos, radians, sin, sqrt

    def km(lat, lon):
        dlat, dlon = radians(lat - WASILLA[0]), radians(lon - WASILLA[1])
        a = sin(dlat / 2) ** 2 + cos(radians(WASILLA[0])) * cos(radians(lat)) * sin(dlon / 2) ** 2
        return 12742 * asin(sqrt(a))

    banner, items = [], []
    try:
        events = get("https://511.alaska.gov/api/v2/get/event", params={"key": key, "format": "json"}).json()
        for ev in events:
            lat, lon = ev.get("Latitude"), ev.get("Longitude")
            if lat is None or lon is None or km(lat, lon) > radius_km:
                continue
            when = datetime.fromtimestamp(ev["LastUpdated"] or ev["Reported"], timezone.utc) if (ev.get("LastUpdated") or ev.get("Reported")) else None
            kind = {"closures": "Closure", "roadwork": "Roadwork", "accidentsAndIncidents": "Crash/incident"}.get(ev.get("EventType"), ev.get("EventType") or "Road event")
            it = Item(f"{kind}: {ev.get('RoadwayName') or 'road'}", "https://511.alaska.gov/",
                      "Alaska 511", "roads", when, clean(ev.get("Description", ""), 400),
                      ev.get("DirectionOfTravel") or "")
            items.append(it)
            if ev.get("IsFullClosure") or ev.get("EventType") == "accidentsAndIncidents":
                banner.append(it)
        log(f"ok   Alaska 511: {len(items)}")
    except Exception as ex:
        log(f"FAIL Alaska 511: {ex}")
    return banner, items


# ---------------------------------------------------------------- render

def norm(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def dedupe(items: list[Item]) -> list[Item]:
    seen: dict[str, Item] = {}
    for it in items:
        # Trooper entries often share a title ("Warrant Arrest — Wasilla"),
        # so they are kept apart by incident link instead.
        k = it.url if it.source == "State Troopers" else norm(it.title)[:80]
        if k in seen:
            first = seen[k]
            if it.source not in first.meta and it.source != first.source:
                first.meta = (first.meta + " · " if first.meta else "") + f"also on {it.source}"
            continue
        seen[k] = it
    return list(seen.values())


def ago(when: datetime | None) -> str:
    if not when:
        return ""
    s = (NOW - when).total_seconds()
    if s < 0:  # future calendar event
        return when.astimezone(AK).strftime("%a %b %-d, %-I:%M %p")
    if s < 3600:
        return f"{max(1, int(s // 60))}m ago"
    if s < 86400:
        return f"{int(s // 3600)}h ago"
    if s < 7 * 86400:
        return when.astimezone(AK).strftime("%a %-I:%M %p")
    return when.astimezone(AK).strftime("%b %-d")


def card(it: Item) -> str:
    e = html.escape
    when_iso = it.when.isoformat() if it.when else ""
    meta = f'<span class="meta">{e(it.meta)}</span>' if it.meta else ""
    summary = f"<p>{e(it.summary)}</p>" if it.summary else ""
    return (
        f'<article data-cat="{it.cat}">'
        f'<div class="top"><span class="src src-{it.cat}">{e(it.source)}</span>'
        f'<time datetime="{when_iso}">{e(ago(it.when))}</time>{meta}</div>'
        f'<h2><a href="{e(it.url)}" target="_blank" rel="noopener">{e(it.title)}</a></h2>'
        f"{summary}</article>"
    )


def render_events(events: list[Item]) -> str:
    if not events:
        return ""
    e = html.escape
    rows = "".join(
        f'<li><a href="{e(ev.url)}" target="_blank" rel="noopener">{e(ev.title)}</a>'
        f'<span>{e(ev.meta)}</span></li>' for ev in events)
    return (f'<details class="events" data-cat="events"><summary>Coming up in Wasilla '
            f'({len(events)})</summary><ul>{rows}</ul></details>')


def render(items: list[Item], banner: list[Item], status: dict[str, int], events: list[Item] = ()) -> str:
    e = html.escape
    updated = NOW.astimezone(AK).strftime("%a %b %-d, %-I:%M %p")
    buttons = '<button class="on" data-f="all">All</button>' + "".join(
        f'<button data-f="{k}">{v}</button>' for k, v in CATS.items())
    alert_html = ""
    if banner:
        alert_html = '<section class="alerts"><h3>Right now</h3>' + "".join(
            f'<details><summary><b>{e(b.title)}</b>'
            f'{" · " + e(b.meta) if b.meta else ""}</summary><p>{e(b.summary)}</p></details>'
            for b in banner) + "</section>"
    cards = "\n".join(card(i) for i in items) or "<p class='empty'>Nothing new right now.</p>"
    return TEMPLATE.format(updated=updated, buttons=buttons, alerts=alert_html, cards=cards,
                           events=render_events(list(events)),
                           count=len(items), status=e(json.dumps(status)))


TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>Mat-Su News</title>
<style>
:root {{ --bg:#f6f4ef; --card:#fff; --ink:#1d1d1f; --muted:#6b6b70; --line:#e4e1d9;
  --news:#2f5d8a; --safety:#a2412c; --roads:#8a6a12; --gov:#3d6b45; --events:#6b4a8a; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#16171a; --card:#202226; --ink:#ececee;
  --muted:#9a9aa2; --line:#2e3036; --news:#7fb0e0; --safety:#ec8a73; --roads:#e0c063;
  --gov:#8fc49a; --events:#bfa0e0; }} }}
* {{ box-sizing:border-box }}
body {{ margin:0; background:var(--bg); color:var(--ink);
  font:16px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif }}
header {{ max-width:760px; margin:0 auto; padding:28px 16px 8px }}
h1 {{ margin:0; font-size:28px; letter-spacing:-.02em }}
.sub {{ color:var(--muted); font-size:14px }}
nav {{ position:sticky; top:0; z-index:2; background:var(--bg); border-bottom:1px solid var(--line) }}
nav div {{ max-width:760px; margin:0 auto; padding:10px 16px; display:flex; gap:8px; overflow-x:auto; scrollbar-width:none }}
nav div::-webkit-scrollbar {{ display:none }}
nav button {{ border:1px solid var(--line); background:var(--card); color:var(--ink);
  border-radius:999px; padding:6px 14px; font:inherit; font-size:14px; white-space:nowrap; cursor:pointer }}
nav button.on {{ background:var(--ink); color:var(--bg); border-color:var(--ink) }}
main {{ max-width:760px; margin:0 auto; padding:12px 16px 60px }}
.alerts {{ background:var(--card); border:1px solid var(--roads); border-left:5px solid var(--roads);
  border-radius:10px; padding:10px 14px; margin:8px 0 16px }}
.alerts h3 {{ margin:0 0 4px; font-size:13px; text-transform:uppercase; letter-spacing:.06em; color:var(--roads) }}
.alerts details {{ padding:4px 0 }} .alerts p {{ white-space:pre-line; color:var(--muted); font-size:14px }}
article {{ background:var(--card); border:1px solid var(--line); border-radius:10px;
  padding:12px 14px; margin:10px 0 }}
.top {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; font-size:13px; color:var(--muted) }}
.src {{ font-weight:600 }}
.src-news {{ color:var(--news) }} .src-safety {{ color:var(--safety) }} .src-roads {{ color:var(--roads) }}
.src-gov {{ color:var(--gov) }} .src-events {{ color:var(--events) }}
.meta::before {{ content:"· " }}
h2 {{ font-size:17px; line-height:1.35; margin:4px 0 2px }}
h2 a {{ color:inherit; text-decoration:none }} h2 a:hover {{ text-decoration:underline }}
article p {{ margin:4px 0 0; color:var(--muted); font-size:14.5px }}
.events {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:10px 14px; margin:10px 0 }}
.events summary {{ font-weight:600; color:var(--events); cursor:pointer }}
.events ul {{ list-style:none; padding:0; margin:6px 0 0 }}
.events li {{ padding:6px 0; border-top:1px solid var(--line); display:flex; flex-wrap:wrap; gap:4px 10px; justify-content:space-between }}
.events li a {{ color:inherit }} .events li span {{ color:var(--muted); font-size:14px }}
.empty {{ color:var(--muted); text-align:center; padding:40px 0 }}
footer {{ max-width:760px; margin:0 auto; padding:0 16px 40px; color:var(--muted); font-size:13px }}
</style>
</head>
<body>
<header>
  <h1>Mat-Su News</h1>
  <div class="sub">Wasilla &amp; the Valley, without Facebook · updated {updated} · {count} items</div>
</header>
<nav><div>{buttons}</div></nav>
<main>
{alerts}
{events}
{cards}
</main>
<footer>Sources: Mat-Su Sentinel (incl. Frontiersman), KTNA, Anchorage Daily News, KTUU,
City of Wasilla, Mat-Su Borough, Alaska State Troopers, National Weather Service, Alaska 511.
Rebuilt every hour.<!-- {status} --></footer>
<script>
const btns = document.querySelectorAll("nav button");
function show(f) {{
  btns.forEach(b => b.classList.toggle("on", b.dataset.f === f));
  document.querySelectorAll("article, .events").forEach(a =>
    a.style.display = (f === "all" || a.dataset.cat === f) ? "" : "none");
  history.replaceState(null, "", f === "all" ? location.pathname : "#" + f);
  if (f === "events") document.querySelector(".events")?.setAttribute("open", "");
}}
btns.forEach(b => b.onclick = () => show(b.dataset.f));
if (location.hash) show(location.hash.slice(1));
</script>
</body>
</html>
"""


def main() -> int:
    items: list[Item] = []
    items += from_feeds()
    items += from_troopers()
    items += from_borough()
    wx_banner, wx_items = from_weather()
    rd_banner, rd_items = from_511()
    items += rd_items  # weather alerts show only in the "Right now" box

    cutoff = NOW - timedelta(days=KEEP_DAYS)
    today = NOW.astimezone(AK).replace(hour=0, minute=0, second=0, microsecond=0)
    events = sorted((i for i in items if i.cat == "events"
                     and i.sort_key >= today.timestamp() and i.when <= today + timedelta(days=21)),
                    key=lambda i: i.when)
    events = dedupe(events)
    kept = [i for i in items if i.cat != "events" and not (i.when and i.when < cutoff)]
    kept = dedupe(kept)
    kept.sort(key=lambda i: i.when or NOW - timedelta(days=KEEP_DAYS), reverse=True)

    status: dict[str, int] = {}
    for it in kept:
        status[it.source] = status.get(it.source, 0) + 1

    OUT.mkdir(exist_ok=True)
    (OUT / "index.html").write_text(render(kept, wx_banner + rd_banner, status, events), encoding="utf-8")
    (OUT / "CNAME").write_text(DOMAIN + "\n")
    (OUT / "robots.txt").write_text("User-agent: *\nDisallow: /\n")
    log(f"wrote {OUT/'index.html'} with {len(kept)} items")
    return 0


if __name__ == "__main__":
    sys.exit(main())
