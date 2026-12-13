"""Feeds zum Abonnieren (0.9.0): Neuigkeiten als RSS, Termine als Kalender.

`rss(site, site_url, now)` -> /feed.xml (RSS 2.0) aus allen Neuigkeiten-Bausteinen,
neueste zuerst, höchstens 30. RSS verlangt volle Adressen: ohne öffentliche
Adresse gibt es keinen Feed ("").

`ics(site, site_url, now)` -> /termine.ics (iCalendar, RFC 5545) aus allen
Terminen mit Datum und Titel. Ohne Uhrzeit ein ganztägiger Termin, mit Uhrzeit
ein Termin von zwei Stunden in Europe/Berlin. Die UID hängt an Baustein, Datum
und Titel: wer einen Termin umbenennt, sieht im Kalender den neuen statt des alten.

Beide sind statische Dateien der Veröffentlichung; ohne Einträge gibt es sie nicht.
"""
import datetime
import email.utils
import hashlib
import html
import re
from urllib.parse import urlsplit

esc = html.escape
TIME_RE = re.compile(r"^(\d{1,2})[:.](\d{2})")
MAX_NEWS = 30

# Europe/Berlin mit den Regeln seit 1996 (letzter Sonntag im März / Oktober).
VTIMEZONE = ["BEGIN:VTIMEZONE", "TZID:Europe/Berlin",
             "BEGIN:DAYLIGHT", "TZOFFSETFROM:+0100", "TZOFFSETTO:+0200", "TZNAME:CEST",
             "DTSTART:19700329T020000", "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU", "END:DAYLIGHT",
             "BEGIN:STANDARD", "TZOFFSETFROM:+0200", "TZOFFSETTO:+0100", "TZNAME:CET",
             "DTSTART:19701025T030000", "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU", "END:STANDARD",
             "END:VTIMEZONE"]


def day(iso):
    try:
        return datetime.date.fromisoformat(iso or "")
    except ValueError:
        return None


def page_url(base, slug):
    return base + "/" + (slug + "/" if slug else "")


def items(site, kind):
    """(Seite, Baustein, Eintrag) aller Bausteine einer Art, in Reihenfolge der Seiten."""
    for pg in site["pages"]:
        for b in pg["blocks"]:
            if b["type"] == kind:
                for it in b.get("items") or []:
                    yield pg, b, it


def has_news(site):
    return any(it.get("title") and day(it.get("date")) for _, _, it in items(site, "news"))


def has_events(site):
    return any(it.get("title") and day(it.get("date")) for _, _, it in items(site, "events"))


def uid(*parts):
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:24]


# --------------------------------------------------------------------- RSS
def rss(site, site_url, now=None):
    base = (site_url or "").rstrip("/")
    if not base:
        return ""
    news = [(d, pg, b, it) for pg, b, it in items(site, "news")
            if it.get("title") and (d := day(it.get("date")))]
    if not news:
        return ""
    news.sort(key=lambda x: x[0], reverse=True)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    name = site["design"]["site_name"]
    desc = site["pages"][0].get("description") or f"Neuigkeiten von {name}"
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>',
           f"<title>{esc(name)}</title>", f"<link>{esc(base)}/</link>",
           f"<description>{esc(desc)}</description>", "<language>de</language>",
           f"<lastBuildDate>{email.utils.format_datetime(now)}</lastBuildDate>",
           f'<atom:link href="{esc(base)}/feed.xml" rel="self" type="application/rss+xml"/>']
    for d, pg, b, it in news[:MAX_NEWS]:
        pub = datetime.datetime(d.year, d.month, d.day, 12, tzinfo=datetime.timezone.utc)
        out.append("<item>"
                   f"<title>{esc(it['title'])}</title>"
                   f"<link>{esc(page_url(base, pg['slug']))}</link>"
                   f"<description>{esc(it.get('text') or '')}</description>"
                   f"<pubDate>{email.utils.format_datetime(pub)}</pubDate>"
                   f'<guid isPermaLink="false">{uid(b["id"], d.isoformat(), it["title"])}</guid>'
                   "</item>")
    out.append("</channel></rss>")
    return "\n".join(out) + "\n"


# --------------------------------------------------------------- iCalendar
def text(v):
    """TEXT nach RFC 5545 3.3.11: \\ ; , und Zeilenumbrüche maskieren."""
    v = str(v or "").replace("\r\n", "\n").replace("\r", "\n")
    return v.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def fold(line):
    """Zeilen über 75 Byte falten (RFC 5545 3.1), ohne UTF-8-Zeichen zu zerteilen."""
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 75:
            out.append(cur)
            cur, size = " ", 1
        cur += ch
        size += n
    out.append(cur)
    return "\r\n".join(out)


def ics(site, site_url, now=None):
    evs = [(d, pg, b, it) for pg, b, it in items(site, "events")
           if it.get("title") and (d := day(it.get("date")))]
    if not evs:
        return ""
    evs.sort(key=lambda x: (x[0], x[3].get("time") or ""))
    now = now or datetime.datetime.now(datetime.timezone.utc)
    stamp = now.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = (site_url or "").rstrip("/")
    host = urlsplit(base).hostname or "webbau.local"
    name = site["design"]["site_name"]
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//OAAP//Webbaukasten//DE", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{text(name)}", "X-WR-TIMEZONE:Europe/Berlin",
             "REFRESH-INTERVAL;VALUE=DURATION:PT6H", "X-PUBLISHED-TTL:PT6H"]
    timed = False
    body = []
    for d, pg, b, it in evs:
        ev = ["BEGIN:VEVENT", f"UID:{uid(b['id'], d.isoformat(), it['title'])}@{host}", f"DTSTAMP:{stamp}"]
        m = TIME_RE.match((it.get("time") or "").strip())
        if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
            timed = True
            ev.append(f"DTSTART;TZID=Europe/Berlin:{d.strftime('%Y%m%d')}T{int(m.group(1)):02d}{m.group(2)}00")
            ev.append("DURATION:PT2H")
        else:
            ev.append(f"DTSTART;VALUE=DATE:{d.strftime('%Y%m%d')}")
            ev.append(f"DTEND;VALUE=DATE:{(d + datetime.timedelta(days=1)).strftime('%Y%m%d')}")
            if it.get("time"):       # „ab mittags“ o. ä.: Wort statt Uhrzeit bleibt in der Beschreibung
                ev.append(f"DESCRIPTION:{text(it['time'])}")
        ev.append(f"SUMMARY:{text(it['title'])}")
        if it.get("place"):
            ev.append(f"LOCATION:{text(it['place'])}")
        if base:
            ev.append(f"URL:{page_url(base, pg['slug'])}")
        ev.append("END:VEVENT")
        body += ev
    lines += (VTIMEZONE if timed else []) + body + ["END:VCALENDAR"]
    return "\r\n".join(fold(x) for x in lines) + "\r\n"
