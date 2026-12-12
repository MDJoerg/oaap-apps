"""Wegweiser — Datenschicht: Areas, Links, Zugriffe in einer SQLite-Datei.

Wenige Tabellen, ein Grundsatz: Was hier liegt, gehört dem Mandanten der
Instanz. Links hängen an der unveränderlichen Benutzer-UUID (RFC-0040),
nie am Benutzernamen; der Name wird nur zur Anzeige mitgeführt.

Die Speichertiefe der Zugriffe ist eine Eigenschaft der Area
(`log_level`): `count` schreibt nur den Zähler am Link, `minimal` den
Zeitpunkt und das Ergebnis, `standard` dazu die gekürzte Adresse und
Geräteklassen, `full` alles, was der Client mitschickt. Wer eine Area
verantwortet, verantwortet auch das.

Kampagnen (0.7, RFC-0144 §10) bündeln Links: ein Baum mit höchstens
vier Ebenen („Sommerfest 2027“ → „Plakate“ → „Innenstadt“). Ein Link
gehört zu höchstens einer Kampagne und trägt einen Kanal (web, social,
print, mail, chat, other); gezählt wird je Kampagne über ihren ganzen
Teilbaum. Der Kurzname (`key`) ist in der Instanz eindeutig und bleibt
fest — er ist der Wert, unter dem andere (Plattform, Zwilling,
Seitenstatistik) die Kampagne wiederfinden.
"""
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

TYPES = ("redirect", "pixel", "download_once", "download_window", "upload_once")
TYPE_LABELS = {
    "redirect": "Weiterleitung",
    "pixel": "Zählpixel",
    "download_once": "Einmal-Download",
    "download_window": "Zeitraum-Download",
    "upload_once": "Einmal-Upload",
}
LOG_LEVELS = ("count", "minimal", "anonymous", "standard", "full")
LOG_LABELS = {
    "count": "nur Zähler",
    "minimal": "Zeitpunkt und Ergebnis",
    # RFC-0144 W2: zählen, woher und womit — ohne jede Adresse. Besucher je Tag
    # nur als Schätzung über einen Tages-Salz, der am nächsten Tag verworfen wird.
    "anonymous": "dazu Herkunft, Gerät, Browser — ohne Adresse",
    "standard": "dazu gekürzte Adresse, Gerät, Browser, Sprache",
    "full": "alles: volle Adresse, User-Agent, Referer, Sprache",
}
RESULTS = ("redirected", "pixel", "landing", "downloaded", "uploaded",
           "pin_wrong", "pin_locked", "expired", "exhausted", "disabled", "not_found",
           # 0.10: eine Weiterleitung vor ihrem „gültig ab“
           "not_yet")

# Pfadsegmente, die die App selbst braucht — als Area-Slug verboten.
RESERVED_SLUGS = {"manage", "admin", "auth", "healthz", "static", "api", "platform"}

# Erzeugte Keys: ohne 0/O/o und 1/l/I, damit sie sich vorlesen lassen.
KEY_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
KEY_MAX = 8

# Kanäle eines Links: kurz, damit sich Kampagnen nach Kanal vergleichen lassen.
CHANNELS = {"web": "Webseite", "social": "Soziale Medien", "print": "Druck",
            "mail": "E-Mail/Newsletter", "chat": "Messenger", "other": "Sonstiges"}
CAMPAIGN_DEPTH = 4
CAMPAIGN_KEY_MAX = 40
# Was als „Aufruf“ einer Kampagne zählt: der Link hat seinen Zweck erfüllt.
SUCCESS_RESULTS = ("redirected", "pixel", "landing", "downloaded", "uploaded")
# W5: ein Aufruf ist ein Mensch — Automaten und Link-Vorschauen zählen nicht mit.
NOT_BOT = "AND COALESCE(a.ua_class, '') <> 'bot'"

PIN_FAILS_BEFORE_LOCK = 5
PIN_LOCK_MINUTES = 15

SCHEMA = """
CREATE TABLE IF NOT EXISTS areas (
  slug TEXT PRIMARY KEY,
  type TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  responsible TEXT NOT NULL DEFAULT '[]',
  open_for_users INTEGER NOT NULL DEFAULT 1,
  active INTEGER NOT NULL DEFAULT 1,
  key_length INTEGER NOT NULL DEFAULT 6,
  custom_keys INTEGER NOT NULL DEFAULT 1,
  default_ttl_days INTEGER NOT NULL DEFAULT 0,
  max_ttl_days INTEGER NOT NULL DEFAULT 0,
  pin_required INTEGER NOT NULL DEFAULT 0,
  pin_min_length INTEGER NOT NULL DEFAULT 4,
  max_file_mb INTEGER NOT NULL DEFAULT 100,
  allowed_extensions TEXT NOT NULL DEFAULT '',
  log_level TEXT NOT NULL DEFAULT 'standard',
  log_retention_days INTEGER NOT NULL DEFAULT 90,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS links (
  id TEXT PRIMARY KEY,
  area TEXT NOT NULL,
  key TEXT NOT NULL,
  key_norm TEXT NOT NULL,
  created_by TEXT NOT NULL,
  created_by_name TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  expires_at TEXT,
  disabled INTEGER NOT NULL DEFAULT 0,
  deleted_at TEXT,
  pin_hash TEXT,
  pin_failures INTEGER NOT NULL DEFAULT 0,
  locked_until TEXT,
  lock_count INTEGER NOT NULL DEFAULT 0,
  target_url TEXT,
  file_name TEXT,
  file_size INTEGER,
  file_sha256 TEXT,
  content_type TEXT,
  valid_from TEXT,
  valid_until TEXT,
  max_downloads INTEGER,
  download_count INTEGER NOT NULL DEFAULT 0,
  state TEXT,
  received_at TEXT,
  hit_count INTEGER NOT NULL DEFAULT 0,
  last_hit_at TEXT,
  UNIQUE(area, key_norm)
);
CREATE INDEX IF NOT EXISTS links_owner ON links(created_by, created_at);
CREATE TABLE IF NOT EXISTS accesses (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  area TEXT NOT NULL,
  link_id TEXT,
  result TEXT NOT NULL,
  ip TEXT,
  ua TEXT,
  ua_class TEXT,
  browser TEXT,
  os TEXT,
  referer TEXT,
  lang TEXT
);
CREATE INDEX IF NOT EXISTS accesses_link ON accesses(link_id, ts);
CREATE INDEX IF NOT EXISTS accesses_area ON accesses(area, ts);
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  display_name TEXT NOT NULL DEFAULT '',
  last_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS campaigns (
  id TEXT PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  parent_id TEXT,
  description TEXT NOT NULL DEFAULT '',
  starts_on TEXT,
  ends_on TEXT,
  archived INTEGER NOT NULL DEFAULT 0,
  created_by TEXT NOT NULL,
  created_by_name TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS campaigns_parent ON campaigns(parent_id);
"""

# Spalten, die nach 0.6 dazukamen: ALTER beim Start, wenn sie fehlen.
LINK_COLUMNS_ADDED = (("campaign_id", "TEXT"), ("channel", "TEXT NOT NULL DEFAULT ''"),
                      # 0.8 (RFC-0144 §2/§3): die Instanz, für die die Plattform den Link
                      # anlegte, und wann er sich zuletzt änderte (`updated_since`).
                      ("owner", "TEXT NOT NULL DEFAULT ''"), ("updated_at", "TEXT"),
                      # 0.10 (Vertrag 0.3): das Etikett des Anlegenden zum Wiederfinden
                      # und die Seite, auf die eine Weiterleitung vor Beginn und
                      # nach Ablauf führt.
                      ("ref", "TEXT NOT NULL DEFAULT ''"), ("fallback_url", "TEXT"))
ACCESS_COLUMNS_ADDED = (("visitor", "TEXT"),)

AREA_INT_FIELDS = ("open_for_users", "active", "key_length", "custom_keys",
                   "default_ttl_days", "max_ttl_days", "pin_required",
                   "pin_min_length", "max_file_mb", "log_retention_days")


# ------------------------------------------------------------------ Zeit

def now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def now_iso():
    return iso(now())


def parse_iso(text):
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# ------------------------------------------------------------- Verbindung

class DB:
    """Eine Verbindung, ein Schloss. Der Server ist mehrfädig, SQLite nicht."""

    def __init__(self, path):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            have = {r[1] for r in self.conn.execute("PRAGMA table_info(links)")}
            for col, ddl in LINK_COLUMNS_ADDED:
                if col not in have:
                    self.conn.execute(f"ALTER TABLE links ADD COLUMN {col} {ddl}")
            have = {r[1] for r in self.conn.execute("PRAGMA table_info(accesses)")}
            for col, ddl in ACCESS_COLUMNS_ADDED:
                if col not in have:
                    self.conn.execute(f"ALTER TABLE accesses ADD COLUMN {col} {ddl}")
            self.conn.execute("CREATE INDEX IF NOT EXISTS links_campaign ON links(campaign_id)")

    def q(self, sql, params=()):
        with self.lock:
            return self.conn.execute(sql, params).fetchall()

    def one(self, sql, params=()):
        with self.lock:
            return self.conn.execute(sql, params).fetchone()

    def x(self, sql, params=()):
        with self.lock:
            cur = self.conn.execute(sql, params)
            return cur.rowcount


def connect(path):
    return DB(path)


# ---------------------------------------------------- Einstellungen

def get_setting(db, key, default=None):
    row = db.one("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


def set_setting(db, key, value):
    db.x("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
         (key, value))


_HOST_LABEL = r"[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?"
_HOST_RE = re.compile(rf"^{_HOST_LABEL}(\.{_HOST_LABEL})*(:[0-9]{{1,5}})?$")
MAX_HOSTS = 20


def normalize_hosts(raw):
    """Öffentliche Adressen der Instanz, wie die Verwaltung sie einträgt: eine je Zeile
    (oder eine Liste). Ohne Schema wird https angenommen, außer bei localhost und 127.*.
    Gibt (Liste von Ursprüngen wie `https://go.example.org`, Fehlerliste) zurück; die
    Reihenfolge bleibt, Doppelte fallen weg, der erste Eintrag ist die Vorgabe."""
    if isinstance(raw, str):
        items = re.split(r"[\n,;]+", raw)
    elif isinstance(raw, (list, tuple)):
        items = [str(x) for x in raw]
    else:
        return [], ["hosts: Liste oder Text erwartet"]
    out, errors = [], []
    for item in items:
        item = item.strip().lower().rstrip("/")
        if not item:
            continue
        scheme = None
        for pre in ("https://", "http://"):
            if item.startswith(pre):
                scheme, item = pre[:-3], item[len(pre):]
        item = item.split("/", 1)[0]
        if not _HOST_RE.match(item):
            errors.append(f"hosts: {item!r} ist kein Hostname")
            continue
        if scheme is None:
            scheme = "http" if item.startswith(("localhost", "127.")) else "https"
        origin = f"{scheme}://{item}"
        if origin not in out:
            out.append(origin)
    if len(out) > MAX_HOSTS:
        errors.append(f"hosts: höchstens {MAX_HOSTS} Adressen")
    return out, errors


def get_hosts(db):
    """Die eingetragenen Adressen als Liste von Ursprüngen; leer, wenn keine gepflegt sind."""
    raw = get_setting(db, "hosts", "")
    return [h for h in raw.split("\n") if h] if raw else []


def set_hosts(db, hosts):
    set_setting(db, "hosts", "\n".join(hosts))


# -------------------------------------------------------------- Benutzer

def touch_user(db, user_id, name, display_name):
    if not user_id:
        return
    db.x("INSERT INTO users(id,name,display_name,last_seen) VALUES(?,?,?,?) "
         "ON CONFLICT(id) DO UPDATE SET name=excluded.name, "
         "display_name=excluded.display_name, last_seen=excluded.last_seen",
         (user_id, name, display_name, now_iso()))


# ----------------------------------------------------------------- Areas

def area_row(row):
    if row is None:
        return None
    a = dict(row)
    try:
        a["responsible"] = json.loads(a["responsible"] or "[]")
    except ValueError:
        a["responsible"] = []
    for f in AREA_INT_FIELDS:
        a[f] = int(a[f])
    a["open_for_users"] = bool(a["open_for_users"])
    a["active"] = bool(a["active"])
    a["custom_keys"] = bool(a["custom_keys"])
    a["pin_required"] = bool(a["pin_required"])
    a["type_label"] = TYPE_LABELS.get(a["type"], a["type"])
    return a


def valid_slug(slug):
    if not slug or len(slug) > 16 or slug in RESERVED_SLUGS:
        return False
    return all(c in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in slug) and slug[0] != "-"


def validate_area(fields, creating):
    """Gibt (bereinigte Felder, Fehlerliste) zurück."""
    out, errors = {}, []
    if creating:
        slug = (fields.get("slug") or "").strip().lower()
        if not valid_slug(slug):
            errors.append("slug: nur a-z, 0-9 und '-', höchstens 16 Zeichen; "
                          "reserviert sind " + ", ".join(sorted(RESERVED_SLUGS)))
        out["slug"] = slug
        t = fields.get("type") or ""
        if t not in TYPES:
            errors.append("type: einer von " + ", ".join(TYPES))
        out["type"] = t
    for name in ("title", "description", "allowed_extensions"):
        if name in fields:
            out[name] = str(fields[name] or "").strip()
    if "allowed_extensions" in out:
        exts = [e.strip().lower().lstrip(".") for e in out["allowed_extensions"].replace(";", ",").split(",")]
        out["allowed_extensions"] = ",".join(e for e in exts if e)
    if "responsible" in fields:
        raw = fields["responsible"]
        if isinstance(raw, str):
            raw = raw.replace(";", ",").replace("\n", ",").split(",")
        names = sorted({str(n).strip() for n in raw if str(n).strip()})
        out["responsible"] = json.dumps(names)
    for name in ("open_for_users", "active", "custom_keys", "pin_required"):
        if name in fields:
            out[name] = 1 if _truthy(fields[name]) else 0
    bounds = {"key_length": (4, KEY_MAX), "default_ttl_days": (0, 36500),
              "max_ttl_days": (0, 36500), "pin_min_length": (3, 12),
              "max_file_mb": (1, 100000), "log_retention_days": (1, 36500)}
    for name, (lo, hi) in bounds.items():
        if name in fields:
            try:
                v = int(fields[name])
            except (TypeError, ValueError):
                errors.append(f"{name}: ganze Zahl erwartet")
                continue
            if v < lo or v > hi:
                errors.append(f"{name}: zwischen {lo} und {hi}")
            out[name] = v
    if "log_level" in fields:
        if fields["log_level"] not in LOG_LEVELS:
            errors.append("log_level: einer von " + ", ".join(LOG_LEVELS))
        out["log_level"] = fields["log_level"]
    return out, errors


def _truthy(v):
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "on", "yes", "ja")


def create_area(db, fields):
    fields = dict(fields)
    fields["created_at"] = now_iso()
    cols = ",".join(fields)
    marks = ",".join("?" for _ in fields)
    db.x(f"INSERT INTO areas({cols}) VALUES({marks})", tuple(fields.values()))
    return get_area(db, fields["slug"])


def update_area(db, slug, fields):
    if not fields:
        return get_area(db, slug)
    sets = ",".join(f"{k}=?" for k in fields)
    db.x(f"UPDATE areas SET {sets} WHERE slug=?", (*fields.values(), slug))
    return get_area(db, slug)


def delete_area(db, slug):
    db.x("DELETE FROM accesses WHERE area=?", (slug,))
    db.x("DELETE FROM links WHERE area=?", (slug,))
    return db.x("DELETE FROM areas WHERE slug=?", (slug,))


def get_area(db, slug):
    return area_row(db.one("SELECT * FROM areas WHERE slug=?", (slug,)))


def list_areas(db):
    return [area_row(r) for r in db.q("SELECT * FROM areas ORDER BY slug")]


def area_counts(db):
    rows = db.q("SELECT area, COUNT(*) AS n, SUM(hit_count) AS hits FROM links "
                "WHERE deleted_at IS NULL GROUP BY area")
    return {r["area"]: {"links": r["n"], "hits": r["hits"] or 0} for r in rows}


# ----------------------------------------------------------------- Links

def link_row(row):
    if row is None:
        return None
    link = dict(row)
    link["disabled"] = bool(link["disabled"])
    link["has_pin"] = bool(link.pop("pin_hash", None))
    return link


def new_key(db, area, length):
    for _ in range(50):
        key = "".join(secrets.choice(KEY_ALPHABET) for _ in range(length))
        if not db.one("SELECT 1 FROM links WHERE area=? AND key_norm=?", (area, key.lower())):
            return key
    raise RuntimeError("kein freier Key gefunden")


def valid_key(key):
    return bool(key) and len(key) <= KEY_MAX and key.isalnum() and key.isascii()


def pin_hash(secret, link_id, pin):
    salt = (secret + ":" + link_id).encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, 60000).hex()


def create_link(db, secret, area, user_id, user_name, fields, key=None, pin=None):
    link_id = uuid.uuid4().hex
    key = key or new_key(db, area["slug"], area["key_length"])
    row = {
        "id": link_id, "area": area["slug"], "key": key, "key_norm": key.lower(),
        "created_by": user_id, "created_by_name": user_name, "created_at": now_iso(),
        "title": fields.get("title", ""), "note": fields.get("note", ""),
        "expires_at": fields.get("expires_at"),
        "pin_hash": pin_hash(secret, link_id, pin) if pin else None,
        "target_url": fields.get("target_url"),
        "valid_from": fields.get("valid_from"), "valid_until": fields.get("valid_until"),
        "max_downloads": fields.get("max_downloads"),
        "state": "waiting" if area["type"] == "upload_once" else None,
        "campaign_id": fields.get("campaign_id"), "channel": fields.get("channel") or "",
        "owner": fields.get("owner") or "",
        "ref": fields.get("ref") or "", "fallback_url": fields.get("fallback_url"),
    }
    row["updated_at"] = row["created_at"]
    cols = ",".join(row)
    db.x(f"INSERT INTO links({cols}) VALUES({','.join('?' for _ in row)})", tuple(row.values()))
    return get_link(db, link_id)


def get_link(db, link_id):
    return link_row(db.one("SELECT * FROM links WHERE id=?", (link_id,)))


def find_link(db, area, key):
    return link_row(db.one("SELECT * FROM links WHERE area=? AND key_norm=? AND deleted_at IS NULL",
                           (area, key.lower())))


def list_links(db, user_id=None, area=None, include_deleted=False, updated_since=None):
    sql, params = "SELECT * FROM links WHERE 1=1", []
    if updated_since:
        sql += " AND COALESCE(updated_at, created_at)>=?"
        params.append(updated_since)
    if not include_deleted:
        sql += " AND deleted_at IS NULL"
    if user_id:
        sql += " AND created_by=?"
        params.append(user_id)
    if area:
        sql += " AND area=?"
        params.append(area)
    sql += " ORDER BY created_at DESC"
    return [link_row(r) for r in db.q(sql, params)]


# 0.10 (Vertrag 0.3): ein Etikett ist eindeutig je Anlegendem -- je Instanz
# (`owner`), wenn die Plattform anlegt, sonst je Person. Gelöschte zählen nicht.
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,99}$")


def valid_ref(ref):
    return bool(REF_RE.match(ref or ""))


def find_by_ref(db, ref, owner="", created_by=None):
    """Der lebende Link mit diesem Etikett im Bereich des Anlegenden, oder None."""
    if not ref:
        return None
    if owner:
        row = db.one("SELECT * FROM links WHERE ref=? AND owner=? AND deleted_at IS NULL", (ref, owner))
    else:
        row = db.one("SELECT * FROM links WHERE ref=? AND owner='' AND created_by=? AND deleted_at IS NULL",
                     (ref, created_by or ""))
    return link_row(row)


def update_link(db, link_id, fields):
    if not fields:
        return get_link(db, link_id)
    fields = dict(fields, updated_at=now_iso())
    sets = ",".join(f"{k}=?" for k in fields)
    db.x(f"UPDATE links SET {sets} WHERE id=?", (*fields.values(), link_id))
    return get_link(db, link_id)


def set_pin(db, secret, link_id, pin):
    db.x("UPDATE links SET pin_hash=?, pin_failures=0, locked_until=NULL, lock_count=0 WHERE id=?",
         (pin_hash(secret, link_id, pin) if pin else None, link_id))


def soft_delete_link(db, link_id):
    return db.x("UPDATE links SET deleted_at=?, file_name=NULL WHERE id=? AND deleted_at IS NULL",
                (now_iso(), link_id))


def set_file(db, link_id, name, size, sha256, content_type, received=False):
    fields = {"file_name": name, "file_size": size, "file_sha256": sha256,
              "content_type": content_type}
    if received:
        fields["state"] = "received"
        fields["received_at"] = now_iso()
    update_link(db, link_id, fields)


def clear_file(db, link_id):
    db.x("UPDATE links SET file_name=NULL, file_size=NULL, file_sha256=NULL, content_type=NULL "
         "WHERE id=?", (link_id,))


# ------------------------------------------------------------ PIN-Prüfung

def check_pin(db, secret, link, pin):
    """Ergebnis: 'ok', 'wrong' oder 'locked'. Zählt je Link, nicht je Adresse."""
    row = db.one("SELECT pin_hash, pin_failures, locked_until, lock_count FROM links WHERE id=?",
                 (link["id"],))
    if row is None or not row["pin_hash"]:
        return "ok"
    ts = now_iso()
    if row["locked_until"] and row["locked_until"] > ts:
        return "locked"
    if pin and hmac.compare_digest(row["pin_hash"], pin_hash(secret, link["id"], pin)):
        db.x("UPDATE links SET pin_failures=0 WHERE id=?", (link["id"],))
        return "ok"
    failures = int(row["pin_failures"]) + 1
    if failures >= PIN_FAILS_BEFORE_LOCK:
        count = int(row["lock_count"]) + 1
        minutes = PIN_LOCK_MINUTES * (2 ** (count - 1))
        until = iso(now() + timedelta(minutes=min(minutes, 60 * 24 * 7)))
        db.x("UPDATE links SET pin_failures=0, lock_count=?, locked_until=? WHERE id=?",
             (count, until, link["id"]))
        return "locked"
    db.x("UPDATE links SET pin_failures=? WHERE id=?", (failures, link["id"]))
    return "wrong"


# -------------------------------------------------------------- Verbrauch

def consume_download(db, link_id):
    """Zählt einen Download — atomar, damit zwei gleichzeitige Klicks einen
    Einmal-Link nicht zweimal ausliefern. True, wenn der Abruf erlaubt war."""
    n = db.x("UPDATE links SET download_count=download_count+1 WHERE id=? AND deleted_at IS NULL "
             "AND (max_downloads IS NULL OR download_count < max_downloads)", (link_id,))
    return n == 1


def consume_upload(db, link_id):
    n = db.x("UPDATE links SET state='receiving' WHERE id=? AND state='waiting' AND deleted_at IS NULL",
             (link_id,))
    return n == 1


def release_upload(db, link_id):
    db.x("UPDATE links SET state='waiting' WHERE id=? AND state='receiving'", (link_id,))


def exhausted(link):
    return link["max_downloads"] is not None and link["download_count"] >= link["max_downloads"]


# -------------------------------------------------------------- Zugriffe

def short_ip(text):
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return ""
    if ip.version == 4:
        return str(ipaddress.ip_network(f"{ip}/24", strict=False).network_address) + "/24"
    return str(ipaddress.ip_network(f"{ip}/48", strict=False).network_address) + "/48"


def classify_ua(ua):
    """Grobe Klassen, nichts Genaues: Bot / Mobil / Desktop und Familien."""
    u = (ua or "").lower()
    if not u:
        return "unknown", "", ""
    bots = ("bot", "crawler", "spider", "preview", "fetch", "curl", "wget", "python-requests",
            "python-urllib", "java/", "go-http-client", "okhttp", "libwww",
            "googleimageproxy", "slack", "whatsapp", "telegram", "discord", "facebookexternalhit",
            "skypeuripreview", "linkcheck", "monitor", "headless", "validator")
    if any(b in u for b in bots):
        klass = "bot"
    elif any(m in u for m in ("mobile", "android", "iphone", "ipad", "ipod")):
        klass = "mobile"
    else:
        klass = "desktop"
    if "edg/" in u or "edge/" in u:
        browser = "Edge"
    elif "opr/" in u or "opera" in u:
        browser = "Opera"
    elif "firefox/" in u or "fxios/" in u:
        browser = "Firefox"
    elif "chrome/" in u or "crios/" in u:
        browser = "Chrome"
    elif "safari/" in u:
        browser = "Safari"
    elif "outlook" in u or "thunderbird" in u:
        browser = "Mailprogramm"
    else:
        browser = "andere"
    if "windows" in u:
        os_name = "Windows"
    elif "android" in u:
        os_name = "Android"
    elif "iphone" in u or "ipad" in u or "ipod" in u:
        os_name = "iOS"
    elif "mac os" in u or "macintosh" in u:
        os_name = "macOS"
    elif "linux" in u or "x11" in u:
        os_name = "Linux"
    else:
        os_name = "andere"
    return klass, browser, os_name


def referer_host(ref):
    if not ref:
        return ""
    ref = ref.split("://", 1)[-1]
    return ref.split("/", 1)[0].split("?", 1)[0].lower()[:200]


def first_lang(header):
    if not header:
        return ""
    return header.split(",", 1)[0].split(";", 1)[0].strip().lower()[:16]


def record_access(db, area, link, result, client):
    """`client` ist ein dict mit ip, ua, referer, lang. Was davon bleibt,
    entscheidet die Stufe der Area."""
    ts = now_iso()
    if link is not None:
        db.x("UPDATE links SET hit_count=hit_count+1, last_hit_at=? WHERE id=?", (ts, link["id"]))
    level = area["log_level"] if area else "minimal"
    if level == "count":
        return
    row = {"ts": ts, "area": area["slug"] if area else "", "link_id": link["id"] if link else None,
           "result": result, "ip": None, "ua": None, "ua_class": None, "browser": None,
           "os": None, "referer": None, "lang": None}
    if level == "anonymous":
        klass, browser, os_name = classify_ua(client.get("ua", ""))
        row.update(ua_class=klass, browser=browser, os=os_name,
                   referer=referer_host(client.get("referer", "")),
                   visitor=visitor_mark(db, ts[:10], client))
    if level in ("standard", "full"):
        klass, browser, os_name = classify_ua(client.get("ua", ""))
        row.update(ua_class=klass, browser=browser, os=os_name,
                   referer=referer_host(client.get("referer", "")),
                   lang=first_lang(client.get("lang", "")),
                   ip=short_ip(client.get("ip", "")))
    if level == "full":
        row.update(ip=client.get("ip", "")[:64], ua=(client.get("ua", "") or "")[:512],
                   referer=(client.get("referer", "") or "")[:1024],
                   lang=(client.get("lang", "") or "")[:128])
    cols = ",".join(row)
    db.x(f"INSERT INTO accesses({cols}) VALUES({','.join('?' for _ in row)})", tuple(row.values()))


def visitor_mark(db, day, client):
    """Eine Schätzung „verschiedene Besucher heute“ ohne Adresse (RFC-0144 §4):
    HMAC über Adresse und User-Agent mit einem Salz, das nur für diesen Tag gilt.
    Am nächsten Tag wird das Salz ersetzt — die Marken von gestern lassen sich
    danach niemandem mehr zuordnen, auch nicht von uns."""
    salt = get_setting(db, "visitor_salt", "")
    if not salt.startswith(day + ":"):
        salt = f"{day}:{secrets.token_hex(16)}"
        set_setting(db, "visitor_salt", salt)
    raw = f"{client.get('ip', '')}|{client.get('ua', '')}".encode("utf-8")
    return hmac.new(salt.encode("utf-8"), raw, hashlib.sha256).hexdigest()[:12]


def day_stats(db, area, day):
    """Je Link einer Area und eines Tages (RFC-0144 §3 `GET stats?day=`, W3): ein
    Aufruf für alle Links statt einer je Link. Nur Zahlen — keine Adresse.
    W5 (0.8.2): Aufrufe und Besucher ohne Automaten (Geräteklasse `bot`, auch
    die Link-Vorschau eines Messengers); die Automaten zählt `bots` für sich."""
    rows = db.q("SELECT link_id, result, ua_class, referer, visitor FROM accesses "
                "WHERE area=? AND substr(ts,1,10)=? AND link_id IS NOT NULL", (area, day))
    out = {}
    for r in rows:
        e = out.setdefault(r["link_id"], {"calls": 0, "bots": 0, "all": 0, "visitors": set(),
                                          "by_referer": {}, "by_class": {}, "by_result": {}})
        e["all"] += 1
        e["by_result"][r["result"]] = e["by_result"].get(r["result"], 0) + 1
        bot = r["ua_class"] == "bot"
        if r["result"] in SUCCESS_RESULTS:
            e["bots" if bot else "calls"] += 1
        if r["visitor"] and not bot:
            e["visitors"].add(r["visitor"])
        if r["referer"]:
            e["by_referer"][r["referer"]] = e["by_referer"].get(r["referer"], 0) + 1
        if r["ua_class"]:
            e["by_class"][r["ua_class"]] = e["by_class"].get(r["ua_class"], 0) + 1
    for e in out.values():
        e["visitors"] = len(e["visitors"])
    return out


def accesses(db, link_id=None, area=None, limit=500, offset=0):
    sql, params = "SELECT * FROM accesses WHERE 1=1", []
    if link_id:
        sql += " AND link_id=?"
        params.append(link_id)
    if area:
        sql += " AND area=?"
        params.append(area)
    sql += " ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?"
    params += [max(1, min(int(limit), 5000)), max(0, int(offset))]
    # Die Tagesmarke (Stufe „anonymous“) zählt nur innerhalb ihres Tages; sie
    # verlässt die App nicht, auch nicht als CSV.
    return [{k: v for k, v in dict(r).items() if k != "visitor"} for r in db.q(sql, params)]


def stats(db, link_id=None, area=None, days=30, link_ids=None):
    where, params = "1=1", []
    if link_ids is not None:
        ids = list(link_ids)
        where += f" AND link_id IN ({','.join('?' for _ in ids)})" if ids else " AND 0"
        params += ids
    if link_id:
        where += " AND link_id=?"
        params.append(link_id)
    if area:
        where += " AND area=?"
        params.append(area)
    since = iso(now() - timedelta(days=days))
    out = {"days": days, "total": 0, "by_result": {}, "by_day": [], "top_referers": [],
           "by_class": {}, "by_browser": {}, "by_os": {}, "by_lang": {}}
    for r in db.q(f"SELECT result, COUNT(*) n FROM accesses WHERE {where} GROUP BY result", params):
        out["by_result"][r["result"]] = r["n"]
        out["total"] += r["n"]
    for r in db.q(f"SELECT substr(ts,1,10) d, COUNT(*) n FROM accesses WHERE {where} AND ts>=? "
                  "GROUP BY d ORDER BY d", params + [since]):
        out["by_day"].append({"day": r["d"], "n": r["n"]})
    for r in db.q(f"SELECT referer, COUNT(*) n FROM accesses WHERE {where} AND referer<>'' "
                  "GROUP BY referer ORDER BY n DESC LIMIT 10", params):
        out["top_referers"].append({"referer": r["referer"], "n": r["n"]})
    for col in ("ua_class", "browser", "os", "lang"):
        key = {"ua_class": "by_class", "browser": "by_browser", "os": "by_os", "lang": "by_lang"}[col]
        for r in db.q(f"SELECT {col} v, COUNT(*) n FROM accesses WHERE {where} AND {col} IS NOT NULL "
                      f"AND {col}<>'' GROUP BY {col} ORDER BY n DESC LIMIT 12", params):
            out[key][r["v"]] = r["n"]
    return out


# ------------------------------------------------------------- Aufräumen

def sweep(db, files_dir, log=print):
    """Nächtlicher Lauf, auch von Hand aufrufbar: alte Zugriffszeilen weg,
    verfallene und verbrauchte Dateien weg. Löscht nie einen Link-Eintrag —
    die Statistik bleibt, nur die Bytes gehen."""
    ts = now_iso()
    removed_rows = 0
    for area in list_areas(db):
        cutoff = iso(now() - timedelta(days=area["log_retention_days"]))
        removed_rows += db.x("DELETE FROM accesses WHERE area=? AND ts<?", (area["slug"], cutoff))
    removed_files = 0
    rows = db.q("SELECT id, area, file_name, expires_at, valid_until, max_downloads, download_count, "
                "deleted_at, state FROM links WHERE file_name IS NOT NULL")
    for r in rows:
        gone = (r["deleted_at"] is not None
                or (r["expires_at"] and r["expires_at"] < ts)
                or (r["valid_until"] and r["valid_until"] < ts)
                or (r["max_downloads"] is not None and r["download_count"] >= r["max_downloads"]))
        if not gone:
            continue
        # Der Name bleibt am Eintrag stehen — die Verwaltung soll noch sehen,
        # WAS hier lag. Nur die Bytes gehen.
        if remove_file(files_dir, r["area"], r["id"]):
            removed_files += 1
    # Dateien gelöschter Links, deren Eintrag den Namen schon verloren hat
    for r in db.q("SELECT id, area FROM links WHERE deleted_at IS NOT NULL"):
        if remove_file(files_dir, r["area"], r["id"]):
            removed_files += 1
    log(f"sweep: {removed_rows} Zugriffszeilen und {removed_files} Dateien entfernt")
    return removed_rows, removed_files


def file_dir(files_dir, area, link_id):
    return os.path.join(files_dir, area, link_id)


def file_path(files_dir, link):
    if not link or not link.get("file_name"):
        return None
    return os.path.join(file_dir(files_dir, link["area"], link["id"]), "content")


def remove_file(files_dir, area, link_id):
    d = file_dir(files_dir, area, link_id)
    if not os.path.isdir(d):
        return False
    for name in os.listdir(d):
        try:
            os.remove(os.path.join(d, name))
        except OSError:
            pass
    try:
        os.rmdir(d)
    except OSError:
        pass
    return True


def write_stream(files_dir, area, link_id, reader, length, chunk=1024 * 256):
    """Schreibt genau `length` Bytes aus `reader` nach <dir>/content und
    liefert (sha256, size). Bricht ab, wenn der Strom früher endet."""
    d = file_dir(files_dir, area, link_id)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, "content.part")
    h = hashlib.sha256()
    written = 0
    with open(tmp, "wb") as fh:
        while written < length:
            data = reader.read(min(chunk, length - written))
            if not data:
                break
            fh.write(data)
            h.update(data)
            written += len(data)
    if written != length:
        os.remove(tmp)
        raise IOError(f"unvollständig: {written} von {length} Bytes")
    os.replace(tmp, os.path.join(d, "content"))
    return h.hexdigest(), written


def safe_filename(name):
    name = os.path.basename((name or "").replace("\\", "/")).strip()
    name = "".join(c for c in name if c.isprintable() and c not in '<>:"|?*')
    return name[:200] or "datei"


def extension_allowed(area, name):
    allowed = [e for e in (area.get("allowed_extensions") or "").split(",") if e]
    if not allowed:
        return True
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return ext in allowed


# ------------------------------------------------------------ Kampagnen

_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "ae", "Ö": "oe", "Ü": "ue"})


def slugify(text):
    text = (text or "").translate(_UMLAUTS).lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:CAMPAIGN_KEY_MAX].strip("-")


def valid_campaign_key(key):
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,%d}" % (CAMPAIGN_KEY_MAX - 1), key or ""))


def campaign_row(row):
    if row is None:
        return None
    c = dict(row)
    c["archived"] = bool(c["archived"])
    return c


def list_campaigns(db):
    """Alle Kampagnen, in Baumreihenfolge (Eltern vor Kindern, Geschwister nach Titel),
    jede mit `path` (Titel von oben), `key_path`, `depth` und `children` (Ids)."""
    rows = [campaign_row(r) for r in db.q("SELECT * FROM campaigns ORDER BY lower(title)")]
    by_id = {c["id"]: c for c in rows}
    kids = {}
    for c in rows:
        parent = c["parent_id"] if c["parent_id"] in by_id else None
        kids.setdefault(parent, []).append(c)
    out = []

    def walk(parent, path, keys, depth):
        for c in kids.get(parent, []):
            c["path"] = path + [c["title"]]
            c["key_path"] = keys + [c["key"]]
            c["depth"] = depth
            c["children"] = [k["id"] for k in kids.get(c["id"], [])]
            out.append(c)
            if depth < 16:
                walk(c["id"], c["path"], c["key_path"], depth + 1)
    walk(None, [], [], 1)
    return out


def get_campaign(db, ref):
    """Nach Id oder Kurzname — mit Pfad wie in list_campaigns."""
    ref = str(ref or "").strip()
    if not ref:
        return None
    for c in list_campaigns(db):
        if c["id"] == ref or c["key"] == ref.lower():
            return c
    return None


def subtree_ids(db, campaign_id):
    camps = {c["id"]: c for c in list_campaigns(db)}
    out, todo = [], [campaign_id]
    while todo:
        cid = todo.pop()
        if cid in camps and cid not in out:
            out.append(cid)
            todo.extend(camps[cid]["children"])
    return out


def _unique_key(db, base, own_id=None):
    base = base or "kampagne"
    key, n = base, 2
    while True:
        row = db.one("SELECT id FROM campaigns WHERE key=?", (key,))
        if row is None or row["id"] == own_id:
            return key
        suffix = f"-{n}"
        key = base[:CAMPAIGN_KEY_MAX - len(suffix)] + suffix
        n += 1


def _day(text, label, errors):
    text = str(text or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        errors.append(f"{label}: Datum als JJJJ-MM-TT")
        return None


def validate_campaign(db, data, existing=None):
    """(Felder, Fehler). Der Kurzname ist nach dem Anlegen fest."""
    errors, fields = [], {}
    if existing is None or "title" in data:
        title = str(data.get("title") or "").strip()
        if not title:
            errors.append("Titel fehlt")
        elif len(title) > 120:
            errors.append("Titel: höchstens 120 Zeichen")
        fields["title"] = title[:120]
    if existing is None:
        key = str(data.get("key") or "").strip().lower()
        if key:
            if not valid_campaign_key(key):
                errors.append(f"Kurzname: Kleinbuchstaben, Ziffern und Bindestrich, höchstens {CAMPAIGN_KEY_MAX} Zeichen")
            elif db.one("SELECT 1 FROM campaigns WHERE key=?", (key,)):
                errors.append("Kurzname: gibt es schon")
        else:
            key = _unique_key(db, slugify(fields.get("title", "")))
        fields["key"] = key
    elif "key" in data and str(data.get("key") or "").strip().lower() not in ("", existing["key"]):
        errors.append("Kurzname: bleibt nach dem Anlegen fest")
    if "description" in data or existing is None:
        desc = str(data.get("description") or "").strip()
        if len(desc) > 2000:
            errors.append("Beschreibung: höchstens 2000 Zeichen")
        fields["description"] = desc[:2000]
    if "parent" in data or existing is None:
        ref = str(data.get("parent") or "").strip()
        if not ref:
            fields["parent_id"] = None
        else:
            parent = get_campaign(db, ref)
            if parent is None:
                errors.append("Übergeordnete Kampagne unbekannt")
            elif existing is not None and parent["id"] in subtree_ids(db, existing["id"]):
                errors.append("Eine Kampagne kann nicht unter sich selbst hängen")
            else:
                below = 1
                if existing is not None:
                    camps = {c["id"]: c for c in list_campaigns(db)}
                    below = max(camps[i]["depth"] for i in subtree_ids(db, existing["id"])) - existing["depth"] + 1
                if parent["depth"] + below > CAMPAIGN_DEPTH:
                    errors.append(f"Höchstens {CAMPAIGN_DEPTH} Ebenen")
                fields["parent_id"] = parent["id"]
    for name, label in (("starts_on", "Beginn"), ("ends_on", "Ende")):
        if name in data or existing is None:
            fields[name] = _day(data.get(name), label, errors)
    start = fields.get("starts_on", (existing or {}).get("starts_on"))
    end = fields.get("ends_on", (existing or {}).get("ends_on"))
    if start and end and end < start:
        errors.append("Ende liegt vor dem Beginn")
    if "archived" in data:
        fields["archived"] = 1 if _truthy(data["archived"]) else 0
    return fields, errors


def create_campaign(db, user_id, user_name, fields):
    ts = now_iso()
    row = {"id": uuid.uuid4().hex, "key": fields["key"], "title": fields["title"],
           "parent_id": fields.get("parent_id"), "description": fields.get("description", ""),
           "starts_on": fields.get("starts_on"), "ends_on": fields.get("ends_on"),
           "archived": fields.get("archived", 0), "created_by": user_id,
           "created_by_name": user_name, "created_at": ts, "updated_at": ts}
    db.x(f"INSERT INTO campaigns({','.join(row)}) VALUES({','.join('?' for _ in row)})", tuple(row.values()))
    return get_campaign(db, row["id"])


def update_campaign(db, campaign_id, fields):
    if fields:
        fields = dict(fields, updated_at=now_iso())
        db.x(f"UPDATE campaigns SET {','.join(f'{k}=?' for k in fields)} WHERE id=?",
             (*fields.values(), campaign_id))
    return get_campaign(db, campaign_id)


def delete_campaign(db, campaign_id):
    """Nur leere Kampagnen gehen weg; sonst archivieren. Gibt eine Absage oder None zurück."""
    if db.one("SELECT 1 FROM campaigns WHERE parent_id=?", (campaign_id,)):
        return "Die Kampagne hat Unterkampagnen — erst diese verschieben oder löschen, oder archivieren."
    if db.one("SELECT 1 FROM links WHERE campaign_id=? AND deleted_at IS NULL", (campaign_id,)):
        return "Der Kampagne sind Links zugeordnet — archivieren statt löschen."
    db.x("UPDATE links SET campaign_id=NULL WHERE campaign_id=?", (campaign_id,))
    db.x("DELETE FROM campaigns WHERE id=?", (campaign_id,))
    return None


def campaign_links(db, campaign_id, deep=True):
    ids = subtree_ids(db, campaign_id) if deep else [campaign_id]
    if not ids:
        return []
    return [link_row(r) for r in db.q(
        f"SELECT * FROM links WHERE deleted_at IS NULL AND campaign_id IN ({','.join('?' for _ in ids)}) "
        "ORDER BY created_at DESC", ids)]


def campaign_counts(db, days=30):
    """Je Kampagne (nur ihre eigenen Links): Links, Zugriffe gesamt, Aufrufe in `days`
    (ohne Automaten, W5)."""
    out = {}
    for r in db.q("SELECT campaign_id c, COUNT(*) n, SUM(hit_count) hits FROM links "
                  "WHERE deleted_at IS NULL AND campaign_id IS NOT NULL GROUP BY campaign_id"):
        out[r["c"]] = {"links": r["n"], "hits": r["hits"] or 0, "recent": 0}
    since = iso(now() - timedelta(days=days))
    ok = ",".join("?" for _ in SUCCESS_RESULTS)
    for r in db.q(f"SELECT l.campaign_id c, COUNT(*) n FROM accesses a JOIN links l ON a.link_id=l.id "
                  f"WHERE l.campaign_id IS NOT NULL AND a.ts>=? AND a.result IN ({ok}) {NOT_BOT} GROUP BY l.campaign_id",
                  (since, *SUCCESS_RESULTS)):
        out.setdefault(r["c"], {"links": 0, "hits": 0, "recent": 0})["recent"] = r["n"]
    return out


def rollup(campaigns, counts):
    """Summen über den Teilbaum je Kampagne: {id: {links, hits, recent}}."""
    by_id = {c["id"]: c for c in campaigns}
    memo = {}

    def total(cid, seen=()):
        if cid in memo:
            return memo[cid]
        own = dict(counts.get(cid) or {"links": 0, "hits": 0, "recent": 0})
        for k in by_id[cid]["children"]:
            if k not in seen:
                t = total(k, seen + (cid,))
                for f in own:
                    own[f] += t[f]
        memo[cid] = own
        return own
    return {cid: total(cid) for cid in by_id}


def campaign_stats(db, campaign_id, days=30):
    """Zahlen einer Kampagne über ihren Teilbaum: die Statistik wie je Link, dazu
    Aufrufe je Kanal, je Unterkampagne und je Link in `days`."""
    links = campaign_links(db, campaign_id)
    ids = [l["id"] for l in links]
    out = stats(db, link_ids=ids, days=days)
    out["links"] = len(ids)
    out["hits"] = sum(l["hit_count"] for l in links)
    since = iso(now() - timedelta(days=days))
    ok = ",".join("?" for _ in SUCCESS_RESULTS)
    out["by_channel"], out["by_link"] = {}, {}
    if ids:
        marks = ",".join("?" for _ in ids)
        for r in db.q(f"SELECT l.channel ch, a.link_id id, COUNT(*) n FROM accesses a JOIN links l ON a.link_id=l.id "
                      f"WHERE a.link_id IN ({marks}) AND a.ts>=? AND a.result IN ({ok}) {NOT_BOT} GROUP BY l.channel, a.link_id",
                      (*ids, since, *SUCCESS_RESULTS)):
            ch = r["ch"] or "none"
            out["by_channel"][ch] = out["by_channel"].get(ch, 0) + r["n"]
            out["by_link"][r["id"]] = r["n"]
    out["recent"] = sum(out["by_link"].values())
    camps = list_campaigns(db)
    me = next((c for c in camps if c["id"] == campaign_id), None)
    totals = rollup(camps, campaign_counts(db, days))
    out["by_child"] = [{"id": k, "key": c["key"], "title": c["title"], **totals[k]}
                       for k in (me["children"] if me else []) for c in camps if c["id"] == k]
    return out
