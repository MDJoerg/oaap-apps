"""Wegweiser — Kurzlinks, Zählpixel und Einmal-Übergaben unter eigener Domain.

Eine Adresse der Form  https://go.example.org/<area>/<key>  wird öffentlich
aufgelöst. Die **Area** sagt, was passiert, und trägt Voreinstellungen
und Verantwortung; der **Key** ist alphanumerisch, höchstens 8 Zeichen.

Fünf Servicetypen: Weiterleitung, Zählpixel, Einmal-Download,
Zeitraum-Download, Einmal-Upload.

Drei Wege in dieselbe App, im Manifest mit verschiedenen Rollen:

- `/`        ist `public` — die Plattform authentifiziert dort nichts,
             entfernt gefälschte Identitäts-Kopfzeilen und bremst je Client
             (RFC-0010). PIN, Fristen und Zähler prüft die App selbst.
- `/manage`  und `/api` sind `user` — die Plattform liefert die geprüfte
             Identität als Kopfzeilen (RFC-0040); API-Schlüssel (RFC-0027)
             kommen denselben Weg. Links gehören an die Benutzer-UUID.
- `/admin`   ist `admin` — Areas anlegen und verantworten lassen.

Einmal-Links entwertet nie der erste GET: Mailprogramme und Messenger
rufen Links beim Empfang für Vorschauen auf. Erst der POST von der
Zwischenseite lädt herunter, erst der PUT lädt hoch.

Seit 0.5.0 (RFC-0118) stehen die angemeldeten Seiten im Rahmen der
Plattform: eine Reiterleiste je nach Rolle (Meine Links, Areas,
Verwaltung), Listen als Listenbericht, „Neuer Link“ und „Neue Area“ auf
eigenen Seiten. Die öffentlichen Seiten bleiben, wie sie sind. Dazu eine
MCP-Tür (/mcp) mit Lesewerkzeugen nach denselben Regeln wie /manage.
"""
import csv
import io
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import mcpdoor
import qr
import store
import ui

VERSION = "0.10.0"
PORT = 8000

DATA_DIR = os.environ.get("WEGWEISER_DATA_DIR", "/data")
DB_PATH = os.path.join(DATA_DIR, "wegweiser.db")
FILES_DIR = os.path.join(DATA_DIR, "files")
APP_SECRET = os.environ.get("OAAP_APP_SECRET", "") or "kein-geheimnis-gesetzt"
# RFC-0043: die Namen, die die Plattform der Instanz mitgibt -- Hauptname zuerst, dann
# Aliasse, dann die Knoten-Adresse, jeder als Ursprung mit Schema. Fehlt die Variable,
# ist die Liste leer und es gelten die von der Verwaltung eingetragenen Adressen.
PLATFORM_HOSTS = store.normalize_hosts(os.environ.get("OAAP_INSTANCE_NAMES", ""))[0]

# RFC-0144 §3: der Vertrag, den diese App der Plattform anbietet. Die Plattform
# spricht als Maschinen-Prinzipal `platform:shortlinks…` -- ein Name mit
# Doppelpunkt, den kein Mensch tragen kann (Benutzernamen sind a-z0-9._-) und
# den nur die Plattform anlegt. Er darf genau eine Area: die der Plattform.
CONTRACT = "oaap.work.shortlinks"
CONTRACT_VERSION = "0.3"
PLATFORM_PRINCIPAL = "platform:shortlinks"
PLATFORM_AREA_CHOICES = ("k", "oaap-k")
OWNER_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

try:
    MAX_UPLOAD_MB = max(1, int(os.environ.get("WEGWEISER_MAX_UPLOAD_MB") or 512))
except ValueError:
    MAX_UPLOAD_MB = 512

MAX_FORM = 64 * 1024
MAX_JSON = 256 * 1024

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo(os.environ.get("WEGWEISER_TZ") or "Europe/Berlin")
except Exception:  # keine Zonendaten im Image — dann eben UTC
    TZ = timezone.utc

esc = ui.esc

GIF = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00"
       b",\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;")

DB = store.connect(DB_PATH)
os.makedirs(FILES_DIR, exist_ok=True)


def log(msg):
    sys.stdout.write(msg + "\n")
    sys.stdout.flush()


# --------------------------------------------------------------- Identität

class Who:
    """Was die Plattform über den Anfragenden sagt (RFC-0040, fünf Kopfzeilen)."""

    def __init__(self, headers):
        self.name = headers.get("X-OAAP-User", "") or ""
        self.id = headers.get("X-OAAP-User-Id", "") or ""
        self.display = urllib.parse.unquote(headers.get("X-OAAP-Display-Name", "") or "")
        self.email = urllib.parse.unquote(headers.get("X-OAAP-Email", "") or "")
        self.roles = {r.strip() for r in (headers.get("X-OAAP-Roles", "") or "").split(",") if r.strip()}
        # Die Plattform (RFC-0144) ist nie Admin und nie Keyuser, auch wenn ihr
        # Schlüssel mehr trüge: sie bekommt genau ihre Area.
        self.is_platform = self.name.startswith(PLATFORM_PRINCIPAL)
        # Kommt die Plattform über die Tür einer App (/platform/shortlinks), nennt
        # das Gateway diese Instanz -- sie ist der Besitzer, und nur ihre Links
        # sind dann zu sehen. Ohne die Kopfzeile spricht die Plattform selbst.
        self.source = ((headers.get("X-OAAP-Source-Instance", "") or "").strip().lower()
                       if self.is_platform else "")
        self.is_admin = "admin" in self.roles and not self.is_platform
        self.is_keyuser = (self.is_admin or "keyuser" in self.roles) and not self.is_platform

    @property
    def known(self):
        return bool(self.id)

    def manages(self, area):
        """Admin überall; Keyuser dort, wo er als Verantwortlicher steht.
        Verantwortliche werden per Benutzername benannt — ein Admin kennt
        keine UUIDs, und die Plattform bietet Apps kein Benutzerverzeichnis."""
        if self.is_platform:
            return area["slug"] == platform_area_slug()
        return self.is_admin or (self.is_keyuser and self.name in (area.get("responsible") or []))

    def may_use(self, area):
        if self.is_platform:
            return bool(area["active"]) and self.manages(area)
        return area["active"] and (self.manages(area) or area["open_for_users"])

    def may_see(self, link, area):
        if self.source:
            return self.manages(area) and (link.get("owner") or "") == self.source
        return link["created_by"] == self.id or self.manages(area)

    def may_edit_campaign(self, campaign):
        """Kampagnen sind in der Instanz für alle sichtbar und zuordenbar; ändern,
        archivieren und löschen darf, wer sie angelegt hat, und die Verwaltung."""
        return self.is_admin or campaign["created_by"] == self.id


# ---------------------------------------------------------------- Zeiten

def parse_when(text):
    """Eingaben von Menschen (lokal, `datetime-local`) und Maschinen (ISO mit Z)
    → ISO-UTC für die Datenbank. Leer bleibt None. Unlesbar → ValueError."""
    text = (text or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        dt = store.parse_iso(text)
        if dt is None:
            dt = datetime.strptime(text, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
        return store.iso(dt)
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text, fmt)
            break
        except ValueError:
            continue
    else:
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"Zeitangabe nicht lesbar: {text}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return store.iso(dt.astimezone(timezone.utc))


# ------------------------------------------------------- Link vorbereiten

def prepare_link(who, area, data, existing=None):
    """Aus Formular- oder JSON-Feldern die Spalten eines Links — mit allen
    Regeln der Area. Gibt (fields, key, pin, errors) zurück."""
    errors, fields = [], {}
    manager = who.manages(area)
    t = area["type"]

    title = str(data.get("title") or "").strip()
    note = str(data.get("note") or "").strip()
    if len(title) > 200:
        errors.append("Titel: höchstens 200 Zeichen")
    if len(note) > 2000:
        errors.append("Notiz: höchstens 2000 Zeichen")
    # 0.8.1: ein PATCH ohne Titel oder Notiz laesst beide stehen (gefunden
    # beim Pausieren aus dem Portal, RFC-0144 Stufe 1: der Titel war weg).
    # Das Formular schickt leere Felder mit (keep_blank_values) -- dort
    # leert ein leeres Feld weiterhin.
    if existing is None or "title" in data:
        fields["title"] = title[:200]
    if existing is None or "note" in data:
        fields["note"] = note[:2000]

    key = None
    if existing is None:
        key = str(data.get("key") or "").strip() or None
        if key:
            if not (area["custom_keys"] and manager):
                errors.append("Wunsch-Keys darf hier nur vergeben, wer die Area verantwortet")
            elif not store.valid_key(key):
                errors.append(f"Key: nur Buchstaben und Ziffern, höchstens {store.KEY_MAX} Zeichen")
            elif store.find_link(DB, area["slug"], key):
                errors.append("Key: in dieser Area schon vergeben")

    pin = data.get("pin")
    pin = str(pin).strip() if pin is not None else None
    if pin:
        if t == "pixel":
            errors.append("Ein Zählpixel kann keine PIN tragen")
        elif len(pin) < area["pin_min_length"]:
            errors.append(f"PIN: mindestens {area['pin_min_length']} Zeichen")
        elif len(pin) > 64:
            errors.append("PIN: höchstens 64 Zeichen")
    elif existing is None and area["pin_required"] and t != "pixel":
        errors.append("Diese Area verlangt eine PIN")

    now = store.now()
    try:
        expires = parse_when(data.get("expires_at")) if "expires_at" in data else (
            existing["expires_at"] if existing else None)
    except ValueError as e:
        errors.append(str(e))
        expires = None
    if existing is None and expires is None:
        if area["default_ttl_days"] > 0:
            expires = store.iso(now + timedelta(days=area["default_ttl_days"]))
        elif not manager and area["max_ttl_days"] > 0:
            expires = store.iso(now + timedelta(days=area["max_ttl_days"]))
    if not manager and area["max_ttl_days"] > 0:
        limit = store.iso(now + timedelta(days=area["max_ttl_days"]))
        if expires is None or expires > limit:
            errors.append(f"Ablauf: höchstens {area['max_ttl_days']} Tage in dieser Area")
    fields["expires_at"] = expires

    if t == "redirect":
        url = str(data.get("target_url") or (existing or {}).get("target_url") or "").strip()
        if not url:
            errors.append("Ziel-URL fehlt")
        elif not web_url(url):
            errors.append("Ziel-URL: muss mit http:// oder https:// beginnen, höchstens 2048 Zeichen")
        fields["target_url"] = url
        # 0.10 (Vertrag 0.3): „gültig ab“ und die Seite davor und danach.
        if "valid_from" in data or existing is None:
            try:
                fields["valid_from"] = parse_when(data.get("valid_from"))
            except ValueError as e:
                errors.append(str(e))
        if "fallback_url" in data or existing is None:
            fb = str(data.get("fallback_url") or "").strip()
            if fb and not web_url(fb):
                errors.append("Seite vor Beginn und nach Ablauf: muss mit http:// oder https:// beginnen, höchstens 2048 Zeichen")
            fields["fallback_url"] = fb or None
        start = fields.get("valid_from", (existing or {}).get("valid_from"))
        if start and expires and start >= expires:
            errors.append("Zeitraum: „gültig bis“ muss nach „gültig ab“ liegen")
    if t in ("download_once", "download_window"):
        for name in ("valid_from", "valid_until"):
            try:
                fields[name] = parse_when(data.get(name)) if name in data else (
                    existing[name] if existing else None)
            except ValueError as e:
                errors.append(str(e))
        if fields.get("valid_from") and fields.get("valid_until") and fields["valid_from"] >= fields["valid_until"]:
            errors.append("Zeitraum: bis muss nach von liegen")
        if t == "download_once":
            fields["max_downloads"] = 1
        else:
            raw = data.get("max_downloads") if "max_downloads" in data else (existing or {}).get("max_downloads")
            if raw in (None, ""):
                fields["max_downloads"] = None
            else:
                try:
                    fields["max_downloads"] = int(raw)
                    if fields["max_downloads"] < 1:
                        raise ValueError
                except (TypeError, ValueError):
                    errors.append("Höchstzahl Downloads: ganze Zahl ab 1, oder leer")
    if existing is not None and "disabled" in data:
        fields["disabled"] = 1 if store._truthy(data["disabled"]) else 0

    # Kampagne (Id oder Kurzname) und Kanal — RFC-0144 §10.
    if "campaign" in data or existing is None:
        ref = str(data.get("campaign") or "").strip()
        if not ref:
            fields["campaign_id"] = None
        else:
            camp = store.get_campaign(DB, ref)
            if camp is None:
                errors.append("Kampagne unbekannt")
            elif camp["archived"] and (existing is None or existing.get("campaign_id") != camp["id"]):
                errors.append("Kampagne ist archiviert")
            else:
                fields["campaign_id"] = camp["id"]
    if "channel" in data or existing is None:
        ch = str(data.get("channel") or "").strip().lower()
        if ch and ch not in store.CHANNELS:
            errors.append("Kanal: " + ", ".join(store.CHANNELS) + " oder leer")
        fields["channel"] = ch if ch in store.CHANNELS else ""
    # 0.10 (Vertrag 0.3): ein eigenes Etikett zum Wiederfinden. Eindeutig
    # prüft die API (409), hier nur die Form.
    if "ref" in data or existing is None:
        ref = str(data.get("ref") or "").strip()
        if ref and not store.valid_ref(ref):
            errors.append("ref: 1 bis 100 Zeichen aus A-Z, a-z, 0-9 und : . _ -, vorne Buchstabe oder Ziffer")
        fields["ref"] = ref if store.valid_ref(ref) else ""
    # RFC-0144 §2: die Instanz, für die die Plattform den Link anlegt. Nur die
    # Plattform setzt sie; von allen anderen wird das Feld überhört.
    if who.source:
        if existing is None:
            fields["owner"] = who.source if OWNER_RE.match(who.source) else ""
    elif who.is_platform and ("owner" in data or existing is None):
        owner = str(data.get("owner") or "").strip().lower()
        if owner and not OWNER_RE.match(owner):
            errors.append("owner: Name einer Instanz (a-z, 0-9, '-')")
        fields["owner"] = owner if OWNER_RE.match(owner) else ""
    return fields, key, pin, errors


def web_url(url):
    return (url.startswith("http://") or url.startswith("https://")) and len(url) <= 2048


def ref_holder(who, fields, existing=None):
    """Der andere lebende Link, der das Etikett aus `fields` schon trägt -- im
    Bereich des Anlegenden (Instanz über die Plattform-Tür, sonst die Person)."""
    ref = fields.get("ref")
    if not ref:
        return None
    if existing is not None:
        owner, creator = existing.get("owner") or "", existing["created_by"]
    else:
        owner, creator = fields.get("owner") or "", who.id
    other = store.find_by_ref(DB, ref, owner, creator)
    return other if other and (existing is None or other["id"] != existing["id"]) else None


# RFC-0144 §4 / D5 (Vertrag 0.2): der Rücklauf. Die Plattform nennt die Namen
# der Instanzen ihres Mandanten (`PUT follow`); ein Link der Plattform-Area mit
# Kampagne, dessen Ziel auf einem dieser Namen liegt, bekommt beim Weiterleiten
# `utm_campaign=<Kampagnen-Kurzname>` und `utm_source=<Kanal>` angehängt -- nur
# diese zwei, nur dorthin. Ein Ziel, das selbst schon `utm_campaign` trägt,
# bleibt, wie es ist.
FOLLOW_MAX = 500
FOLLOW_HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?)+$")


def follow_hosts():
    try:
        v = json.loads(store.get_setting(DB, "follow_hosts", "[]") or "[]")
    except ValueError:
        return set()
    return {str(h) for h in v} if isinstance(v, list) else set()


def normalize_follow(raw):
    """Die Liste der Plattform -> (Hostnamen, Fehler). Ein Eintrag darf ein
    Ursprung (https://name) oder ein bloßer Name sein; Pfad und Port fallen weg."""
    if not isinstance(raw, list):
        return [], ["hosts: eine Liste"]
    out, errors = [], []
    for item in raw[:FOLLOW_MAX + 1]:
        h = str(item or "").strip().lower()
        if "://" in h:
            h = urllib.parse.urlsplit(h).hostname or ""
        h = h.split("/", 1)[0].split(":", 1)[0].rstrip(".")
        if not FOLLOW_HOST_RE.match(h):
            errors.append(f"kein Hostname: {str(item)[:80]}")
            continue
        if h not in out:
            out.append(h)
    if len(out) > FOLLOW_MAX:
        errors.append(f"höchstens {FOLLOW_MAX} Namen")
    return out, errors


def follow_target(area, link):
    """Das Ziel, wie der Besucher es bekommt (D5)."""
    target = link.get("target_url") or ""
    if not target or area["slug"] != platform_area_slug() or not link.get("campaign_id"):
        return target
    try:
        u = urllib.parse.urlsplit(target)
    except ValueError:
        return target
    if u.scheme != "https" or (u.hostname or "").lower() not in follow_hosts():
        return target
    q = urllib.parse.parse_qsl(u.query, keep_blank_values=True)
    if any(k.lower() == "utm_campaign" for k, _v in q):
        return target
    c = store.get_campaign(DB, link["campaign_id"])
    if not c:
        return target
    q.append(("utm_campaign", c["key"]))
    if link.get("channel"):
        q.append(("utm_source", link["channel"]))
    return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, urllib.parse.urlencode(q), u.fragment))


def platform_area_slug():
    """Die Area der Plattform, wenn es sie schon gibt (Einstellung), sonst ''."""
    return store.get_setting(DB, "platform_area", "") or ""


def ensure_platform_area():
    """Legt beim ersten Ruf der Plattform ihre Area an: Weiterleitungen, für
    niemanden sonst offen, Stufe „anonymous“ (W2), 90 Tage (D4). Kurz, weil sie
    auf Flyern steht: `k`, sonst `oaap-k`, wenn `k` schon vergeben ist."""
    slug = platform_area_slug()
    if slug and store.get_area(DB, slug):
        return store.get_area(DB, slug)
    slug = next((c for c in PLATFORM_AREA_CHOICES if not store.get_area(DB, c)), "")
    if not slug:
        raise ApiError(409, "Keine freie Area für die Plattform (k, oaap-k)", "conflict")
    area = store.create_area(DB, {
        "slug": slug, "type": "redirect", "title": "Kurzlinks der Plattform",
        "description": "Links, die Apps des Mandanten über die Plattform anlegen (RFC-0144).",
        "responsible": "[]", "open_for_users": 0, "active": 1, "key_length": 6,
        "custom_keys": 1, "default_ttl_days": 0, "max_ttl_days": 0, "pin_required": 0,
        "pin_min_length": 4, "max_file_mb": 1, "allowed_extensions": "",
        "log_level": "anonymous", "log_retention_days": 90})
    store.set_setting(DB, "platform_area", slug)
    return area


def all_hosts(default=""):
    """Plattform-Namen zuerst, dann die ergänzten, ohne Doppelte; `default` (wenn bekannt)
    nach vorn. Leer, wenn es weder das eine noch das andere gibt."""
    hosts = list(dict.fromkeys(PLATFORM_HOSTS + store.get_hosts(DB)))
    if default in hosts:
        hosts.remove(default)
        hosts.insert(0, default)
    return hosts


def hosts_json(request_base):
    hosts = all_hosts(store.get_setting(DB, "default_host", ""))
    return {"hosts": hosts, "platform": list(PLATFORM_HOSTS), "extra": store.get_hosts(DB),
            "default": (hosts or [request_base])[0], "configured": bool(hosts)}


def link_json(link, bases, area=None):
    """`bases`: die öffentlichen Ursprünge (Handler.bases()); `url` nutzt den ersten, `urls` alle."""
    if isinstance(bases, str):
        bases = [bases]
    out = {k: v for k, v in link.items() if k not in ("key_norm", "pin_failures", "lock_count")}
    out["url"] = f"{bases[0]}/{link['area']}/{link['key']}"
    out["urls"] = [f"{b}/{link['area']}/{link['key']}" for b in bases]
    out["type"] = area["type"] if area else None
    out["locked"] = bool(link.get("locked_until") and link["locked_until"] > store.now_iso())
    out["file_present"] = bool(store.file_path(FILES_DIR, link) and os.path.exists(store.file_path(FILES_DIR, link)))
    out["campaign"] = campaign_brief(link.get("campaign_id"))
    return out


def campaign_brief(campaign_id, camps=None):
    if not campaign_id:
        return None
    if camps is None:
        c = store.get_campaign(DB, campaign_id)
    else:
        c = camps.get(campaign_id)
    if c is None:
        return None
    return {"id": c["id"], "key": c["key"], "title": c["title"], "path": c["path"]}


def campaign_json(c, who, totals=None):
    out = {k: c[k] for k in ("id", "key", "title", "parent_id", "description", "starts_on",
                             "ends_on", "archived", "created_by_name", "created_at", "updated_at",
                             "path", "key_path", "depth", "children")}
    out["may_edit"] = who.may_edit_campaign(c)
    if totals is not None:
        out["totals"] = totals.get(c["id"], {"links": 0, "hits": 0, "recent": 0})
    return out


def campaign_options(selected="", include_archived_id=""):
    """<option>-Liste für die Auswahl einer Kampagne, eingerückt nach Ebene."""
    out = ['<option value="">— keine —</option>']
    for c in store.list_campaigns(DB):
        if c["archived"] and c["id"] != include_archived_id:
            continue
        pad = "\u00a0\u00a0" * (c["depth"] - 1)
        sel = " selected" if selected in (c["id"], c["key"]) else ""
        out.append(f'<option value="{esc(c["id"])}"{sel}>{pad}{esc(c["title"])}</option>')
    return "".join(out)


def channel_options(selected=""):
    return '<option value="">— offen —</option>' + "".join(
        f'<option value="{k}"{" selected" if selected == k else ""}>{esc(v)}</option>'
        for k, v in store.CHANNELS.items())


def area_json(area, who):
    if who.is_admin:
        out = dict(area)
    else:
        keep = ("slug", "type", "type_label", "title", "description", "key_length", "custom_keys",
                "default_ttl_days", "max_ttl_days", "pin_required", "pin_min_length",
                "max_file_mb", "allowed_extensions", "open_for_users", "active")
        out = {k: area[k] for k in keep}
    out["manager"] = who.manages(area)
    return out


class ApiError(Exception):
    def __init__(self, status, message, code="bad_request"):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code


# ----------------------------------------------------------------- Server

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "oaap-wegweiser/" + VERSION

    # ---- Werkzeug

    def log_message(self, fmt, *args):
        sys.stdout.write("%s %s\n" % (self.address_string(), fmt % args))

    def client_info(self):
        ip = (self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
              or self.client_address[0])
        return {"ip": ip, "ua": self.headers.get("User-Agent", ""),
                "referer": self.headers.get("Referer", ""),
                "lang": self.headers.get("Accept-Language", "")}

    def base_url(self):
        """Der Ursprung, unter dem diese Anfrage hereinkam."""
        host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "localhost"
        scheme = self.headers.get("X-Forwarded-Proto") or ("http" if host.startswith(("localhost", "127.")) else "https")
        return f"{scheme}://{host}"

    def bases(self):
        """Die öffentlichen Ursprünge für Link-Adressen: die Namen der Plattform (RFC-0043,
        `OAAP_INSTANCE_NAMES`, Hauptname zuerst) plus die von der Verwaltung ergänzten; die
        Vorgabe steht vorn -- gewählt von der Verwaltung, sonst der erste Plattform-Name.
        Ohne alles der Ursprung der Anfrage."""
        return all_hosts(store.get_setting(DB, "default_host", "")) or [self.base_url()]

    def pick_base(self, bases, strict=True):
        """?host=… wählt einen der Ursprünge (Hostname oder ganzer Ursprung); ohne Angabe der erste.
        Unbekannt: 422 in der API, auf Seiten die Vorgabe."""
        want = str(self.query.get("host") or "").strip().lower().rstrip("/")
        if not want:
            return bases[0]
        for b in bases:
            if want in (b, b.split("://", 1)[1]):
                return b
        if strict:
            raise ApiError(422, "host ist keine eingetragene Adresse", "validation")
        return bases[0]

    def send_bytes(self, status, body, ctype, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status, doc, extra=()):
        self.send_bytes(status, json.dumps(doc, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8", [("Cache-Control", "no-store"), *extra])

    def send_html(self, status, text, extra=()):
        self.send_bytes(status, text.encode("utf-8"), "text/html; charset=utf-8",
                        [("Cache-Control", "no-store"), *extra])

    def redirect(self, location, status=303):
        self.send_response(status)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def api_error(self, status, message, code="bad_request"):
        self.send_json(status, {"error": {"message": message, "code": code}})

    def content_length(self):
        try:
            return int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return -1

    def read_form(self):
        n = self.content_length()
        if n < 0 or n > MAX_FORM:
            return {}
        self.body_done = True
        raw = self.rfile.read(n).decode("utf-8", "replace") if n else ""
        return {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}

    def read_json(self):
        n = self.content_length()
        if n < 0 or n > MAX_JSON:
            raise ApiError(413, "Anfrage zu groß")
        self.body_done = True
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        try:
            doc = json.loads(raw)
        except ValueError:
            raise ApiError(400, "Kein gültiges JSON")
        if not isinstance(doc, dict):
            raise ApiError(400, "Ein JSON-Objekt wird erwartet")
        return doc

    def drain(self):
        """Body verwerfen, den wir nicht wollen — sonst hängt die Verbindung.
        Aber nur einmal: ein zweites Lesen wartet auf Bytes, die nie kommen."""
        if getattr(self, "body_done", False):
            return
        self.body_done = True
        n = self.content_length()
        while n > 0:
            chunk = self.rfile.read(min(n, 65536))
            if not chunk:
                break
            n -= len(chunk)

    # ---- Verteilen

    def do_GET(self):
        self.dispatch("GET")

    def do_HEAD(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PUT(self):
        self.dispatch("PUT")

    def do_PATCH(self):
        self.dispatch("PATCH")

    def do_DELETE(self):
        self.dispatch("DELETE")

    def dispatch(self, method):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        self.body_done = False
        self.query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        parts = [urllib.parse.unquote(p) for p in path.strip("/").split("/") if p]
        try:
            if path == "/healthz":
                self.send_json(200, {"status": "ok", "version": VERSION})
            elif path == "/mcp":
                # Eigene Route im Manifest (user): das Gateway hat die Person
                # angemeldet und reicht sie in den X-OAAP-Kopfzeilen durch.
                DOOR.serve(self)
            elif parts and parts[0] == "api":
                self.api(method, parts[1:])
            elif parts and parts[0] == "manage":
                self.manage(method, parts[1:])
            elif parts and parts[0] == "admin":
                self.admin(method, parts[1:])
            else:
                self.public(method, parts)
        except ApiError as e:
            self.drain()
            self.api_error(e.status, e.message, e.code)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # =============================================================== public

    def public(self, method, parts):
        if len(parts) != 2:
            self.drain()
            self.send_html(404, ui.not_found_page())
            return
        slug, key = parts
        for ext in (".gif", ".png"):
            if key.lower().endswith(ext):
                key = key[:-len(ext)]
        area = store.get_area(DB, slug)
        if area is None or not area["active"]:
            self.drain()
            self.send_html(404, ui.not_found_page())
            return
        client = self.client_info()
        link = store.find_link(DB, slug, key) if store.valid_key(key) else None

        def deny(result, page=None, status=404):
            self.drain()
            store.record_access(DB, area, link, result, client)
            self.send_html(status, page or ui.not_found_page())

        if link is None:
            return deny("not_found")
        ts = store.now_iso()
        t = area["type"]
        downloadish = t in ("download_once", "download_window")
        if link["disabled"]:
            return deny("disabled")

        def fall_back(result):
            # 0.10 (Vertrag 0.3): eine Weiterleitung vor Beginn oder nach Ablauf
            # führt auf die Seite, die der Anlegende gewählt hat -- sonst 404.
            if method not in ("GET", "HEAD") or not link.get("fallback_url"):
                return deny(result)
            self.drain()
            store.record_access(DB, area, link, result, client)
            self.redirect(link["fallback_url"], 302)

        if t == "redirect" and link["expires_at"] and link["expires_at"] < ts:
            return fall_back("expired")
        if t == "redirect" and link.get("valid_from") and link["valid_from"] > ts:
            return fall_back("not_yet")
        if link["expires_at"] and link["expires_at"] < ts:
            return deny("expired", ui.gone_page("Nicht mehr verfügbar", "Dieser Link ist abgelaufen.") if downloadish or t == "upload_once" else None,
                        410 if downloadish or t == "upload_once" else 404)
        url = f"/{slug}/{link['key']}"

        if t == "pixel":
            if method != "GET":
                return deny("not_found")
            store.record_access(DB, area, link, "pixel", client)
            self.send_bytes(200, GIF, "image/gif", [("Cache-Control", "no-store, private, max-age=0"),
                                                     ("Pragma", "no-cache"), ("Expires", "0")])
            return

        if t == "redirect":
            if method == "GET":
                if not link["has_pin"]:
                    store.record_access(DB, area, link, "redirected", client)
                    self.redirect(follow_target(area, link), 302)
                else:
                    store.record_access(DB, area, link, "landing", client)
                    self.send_html(200, ui.landing_redirect(link, url))
                return
            if method == "POST":
                form = self.read_form()
                verdict = store.check_pin(DB, APP_SECRET, link, form.get("pin", ""))
                if verdict == "ok":
                    store.record_access(DB, area, link, "redirected", client)
                    self.redirect(follow_target(area, link), 302)
                elif verdict == "locked":
                    store.record_access(DB, area, link, "pin_locked", client)
                    self.send_html(429, ui.landing_redirect(link, url, "Zu viele Fehlversuche. Dieser Link ist vorübergehend gesperrt."))
                else:
                    store.record_access(DB, area, link, "pin_wrong", client)
                    self.send_html(403, ui.landing_redirect(link, url, "Die PIN stimmt nicht."))
                return
            return deny("not_found")

        if downloadish:
            path = store.file_path(FILES_DIR, link)
            if not path or not os.path.exists(path):
                if store.exhausted(link):
                    return deny("exhausted", ui.gone_page("Nicht mehr verfügbar", "Diese Datei wurde bereits abgeholt."), 410)
                return deny("not_found")
            if store.exhausted(link):
                return deny("exhausted", ui.gone_page("Nicht mehr verfügbar", "Diese Datei wurde bereits abgeholt."), 410)
            if link["valid_until"] and link["valid_until"] < ts:
                return deny("expired", ui.gone_page("Nicht mehr verfügbar", "Die Frist für diesen Download ist vorbei."), 410)
            if link["valid_from"] and link["valid_from"] > ts:
                return deny("expired", ui.gone_page("Noch nicht verfügbar",
                                                    f"Dieser Download ist ab {ui.fmt_dt(link['valid_from'], TZ)} möglich."), 404)
            if method == "GET":
                store.record_access(DB, area, link, "landing", client)
                self.send_html(200, ui.landing_download(link, area, url, link["has_pin"]))
                return
            if method == "POST":
                form = self.read_form()
                if link["has_pin"]:
                    verdict = store.check_pin(DB, APP_SECRET, link, form.get("pin", ""))
                    if verdict == "locked":
                        store.record_access(DB, area, link, "pin_locked", client)
                        self.send_html(429, ui.landing_download(link, area, url, True, "Zu viele Fehlversuche. Dieser Link ist vorübergehend gesperrt."))
                        return
                    if verdict == "wrong":
                        store.record_access(DB, area, link, "pin_wrong", client)
                        self.send_html(403, ui.landing_download(link, area, url, True, "Die PIN stimmt nicht."))
                        return
                if not store.consume_download(DB, link["id"]):
                    return deny("exhausted", ui.gone_page("Nicht mehr verfügbar", "Diese Datei wurde bereits abgeholt."), 410)
                store.record_access(DB, area, link, "downloaded", client)
                self.stream_file(link, path)
                fresh = store.get_link(DB, link["id"])
                if fresh and store.exhausted(fresh):
                    store.remove_file(FILES_DIR, link["area"], link["id"])
                return
            return deny("not_found")

        if t == "upload_once":
            if link["state"] != "waiting":
                return deny("exhausted", ui.gone_page("Link verbraucht", "Über diesen Link wurde bereits eine Datei hochgeladen."), 410)
            if method == "GET":
                store.record_access(DB, area, link, "landing", client)
                self.send_html(200, ui.landing_upload(link, area, url, link["has_pin"],
                                                      min(area["max_file_mb"], MAX_UPLOAD_MB),
                                                      area["allowed_extensions"]))
                return
            if method == "PUT":
                self.receive_upload(area, link, client)
                return
            return deny("not_found")
        return deny("not_found")

    def receive_upload(self, area, link, client):
        """Der eine Upload. Prüfen, dann den Zustand atomar belegen, dann
        strömen — und bei jedem Fehler den Zustand wieder freigeben."""
        if link["has_pin"]:
            verdict = store.check_pin(DB, APP_SECRET, link, self.headers.get("X-Pin", ""))
            if verdict != "ok":
                self.drain()
                store.record_access(DB, area, link, "pin_locked" if verdict == "locked" else "pin_wrong", client)
                self.api_error(429 if verdict == "locked" else 403,
                               "Zu viele Fehlversuche." if verdict == "locked" else "Die PIN stimmt nicht.", "pin")
                return
        length = self.content_length()
        limit = min(area["max_file_mb"], MAX_UPLOAD_MB) * 1024 * 1024
        name = store.safe_filename(urllib.parse.unquote(self.headers.get("X-File-Name", "")))
        if length <= 0:
            self.drain()
            self.api_error(411, "Content-Length fehlt oder ist null", "length_required")
            return
        if length > limit:
            self.drain()
            self.api_error(413, f"Die Datei ist zu groß (höchstens {limit // (1024 * 1024)} MB).", "too_large")
            return
        if not store.extension_allowed(area, name):
            self.drain()
            self.api_error(415, "Diese Dateiendung ist hier nicht erlaubt.", "extension")
            return
        if not store.consume_upload(DB, link["id"]):
            self.drain()
            store.record_access(DB, area, link, "exhausted", client)
            self.api_error(410, "Über diesen Link wurde bereits eine Datei hochgeladen.", "gone")
            return
        self.body_done = True
        try:
            sha, size = store.write_stream(FILES_DIR, area["slug"], link["id"], self.rfile, length)
        except (IOError, OSError) as e:
            store.release_upload(DB, link["id"])
            log(f"upload abgebrochen {link['area']}/{link['key']}: {e}")
            self.api_error(400, "Die Übertragung war unvollständig.", "incomplete")
            return
        store.set_file(DB, link["id"], name, size, sha,
                       self.headers.get("Content-Type") or "application/octet-stream", received=True)
        store.record_access(DB, area, link, "uploaded", client)
        self.send_json(201, {"received": True, "name": name, "size": size, "sha256": sha})

    def stream_file(self, link, path, inline=False):
        size = os.path.getsize(path)
        name = link["file_name"] or "datei"
        ascii_name = name.encode("ascii", "replace").decode("ascii").replace('"', "")
        quoted = urllib.parse.quote(name)
        disposition = "inline" if inline else "attachment"
        self.send_response(200)
        self.send_header("Content-Type", link.get("content_type") or "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quoted}")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(1024 * 256)
                if not chunk:
                    break
                self.wfile.write(chunk)

    # ================================================================= API

    def who(self):
        who = Who(self.headers)
        if not who.known:
            raise ApiError(401, "Keine Identität von der Plattform erhalten", "unauthenticated")
        store.touch_user(DB, who.id, who.name, who.display)
        return who

    def api(self, method, parts):
        if not parts or parts[0] != "v1":
            raise ApiError(404, "Unbekannter API-Pfad", "not_found")
        who = self.who()
        parts = parts[1:]
        bases = self.bases()
        head = parts[0] if parts else ""

        if head == "about" and len(parts) == 1 and method == "GET":
            # RFC-0144 §3: was die Plattform prüft, bevor sie die Instanz zum
            # Kurzlinkdienst des Mandanten macht. Ihr erster Ruf legt die Area an.
            area = ensure_platform_area() if who.is_platform else None
            self.send_json(200, {"contract": CONTRACT, "contract_version": CONTRACT_VERSION,
                                 "app": "wegweiser", "version": VERSION, "hosts": bases,
                                 "channels": list(store.CHANNELS),
                                 "area": area["slug"] if area else platform_area_slug() or None})
            return

        if head == "follow" and len(parts) == 1:
            # Vertrag 0.2 (D5): die Namen der Instanzen des Mandanten. Nur die
            # Plattform selbst -- nicht eine App über ihre Tür, nicht ein Admin.
            if not who.is_platform or who.source:
                raise ApiError(403, "Nur die Plattform nennt die Namen ihres Mandanten", "forbidden")
            if method == "GET":
                self.send_json(200, {"hosts": sorted(follow_hosts())})
                return
            if method == "PUT":
                hosts, errors = normalize_follow(self.read_json().get("hosts"))
                if errors:
                    raise ApiError(422, "; ".join(errors[:5]), "validation")
                store.set_setting(DB, "follow_hosts", json.dumps(sorted(hosts)))
                self.send_json(200, {"hosts": sorted(hosts)})
                return
            raise ApiError(405, "GET oder PUT", "method")

        if head == "stats" and len(parts) == 1 and method == "GET":
            # W3: ein Ruf je Tag für alle Links einer Area, mit Kampagne und Kanal.
            slug = platform_area_slug() if who.is_platform else str(self.query.get("area") or "")
            area = store.get_area(DB, slug) if slug else None
            if area is None:
                raise ApiError(404, "Area unbekannt", "not_found")
            if not who.manages(area):
                raise ApiError(403, "Nur wer die Area verantwortet, sieht ihre Zahlen", "forbidden")
            day = str(self.query.get("day") or store.now_iso()[:10])
            if not DAY_RE.match(day):
                raise ApiError(422, "day: JJJJ-MM-TT", "validation")
            per = store.day_stats(DB, area["slug"], day)
            camps = {c["id"]: c for c in store.list_campaigns(DB)}
            links = []
            for link in store.list_links(DB, area=area["slug"], include_deleted=True):
                if link["id"] not in per or (who.source and (link.get("owner") or "") != who.source):
                    continue
                c = camps.get(link.get("campaign_id"))
                links.append(dict(per[link["id"]], id=link["id"], key=link["key"],
                                  campaign=c["key"] if c else None,
                                  channel=link.get("channel") or "", owner=link.get("owner") or ""))
            self.send_json(200, {"area": area["slug"], "day": day, "links": links})
            return

        if head == "hosts" and len(parts) == 1:
            if method == "GET":
                self.send_json(200, hosts_json(self.base_url()))
                return
            if method == "PUT":
                self.need_admin(who)
                data = self.read_json()
                extra, errors = store.normalize_hosts(data.get("hosts", []))
                if errors:
                    raise ApiError(422, "; ".join(errors), "validation")
                default = str(data.get("default") or "").strip().lower().rstrip("/")
                if default and default not in PLATFORM_HOSTS + extra:
                    raise ApiError(422, "default muss eine der Adressen sein", "validation")
                store.set_hosts(DB, extra)
                store.set_setting(DB, "default_host", default)
                self.send_json(200, hosts_json(self.base_url()))
                return
            raise ApiError(405, "Methode nicht erlaubt", "method")

        if head == "me" and method == "GET":
            areas = [area_json(a, who) for a in store.list_areas(DB) if who.may_use(a) or who.manages(a)]
            self.send_json(200, {"id": who.id, "name": who.name, "display_name": who.display,
                                 "roles": sorted(who.roles), "admin": who.is_admin, "areas": areas})
            return

        if head == "areas":
            if len(parts) == 1:
                if method == "GET":
                    areas = store.list_areas(DB)
                    if not who.is_admin:
                        areas = [a for a in areas if who.may_use(a) or who.manages(a)]
                    self.send_json(200, {"areas": [area_json(a, who) for a in areas]})
                    return
                if method == "POST":
                    self.need_admin(who)
                    fields, errors = store.validate_area(self.read_json(), creating=True)
                    if not errors and store.get_area(DB, fields["slug"]):
                        errors.append("slug: gibt es schon")
                    if errors:
                        raise ApiError(422, "; ".join(errors), "validation")
                    area = store.create_area(DB, fields)
                    self.send_json(201, {"area": area_json(area, who)})
                    return
                raise ApiError(405, "Methode nicht erlaubt", "method")
            area = store.get_area(DB, parts[1])
            if area is None:
                raise ApiError(404, "Area unbekannt", "not_found")
            sub = parts[2] if len(parts) > 2 else ""
            if not sub:
                if method == "GET":
                    if not (who.manages(area) or who.may_use(area)):
                        raise ApiError(403, "Keine Berechtigung für diese Area", "forbidden")
                    self.send_json(200, {"area": area_json(area, who)})
                    return
                if method in ("PATCH", "PUT"):
                    self.need_admin(who)
                    fields, errors = store.validate_area(self.read_json(), creating=False)
                    if errors:
                        raise ApiError(422, "; ".join(errors), "validation")
                    self.send_json(200, {"area": area_json(store.update_area(DB, area["slug"], fields), who)})
                    return
                if method == "DELETE":
                    self.need_admin(who)
                    for link in store.list_links(DB, area=area["slug"], include_deleted=True):
                        store.remove_file(FILES_DIR, area["slug"], link["id"])
                    store.delete_area(DB, area["slug"])
                    self.send_json(200, {"deleted": area["slug"]})
                    return
                raise ApiError(405, "Methode nicht erlaubt", "method")
            if not who.manages(area):
                raise ApiError(403, "Nur wer die Area verantwortet, sieht ihre Zahlen", "forbidden")
            if sub == "stats" and method == "GET":
                self.send_json(200, {"area": area["slug"], "stats": store.stats(DB, area=area["slug"], days=self.days())})
                return
            if sub == "accesses" and method == "GET":
                self.send_accesses(store.accesses(DB, area=area["slug"], limit=self.query.get("limit", 500),
                                                  offset=self.query.get("offset", 0)), f"{area['slug']}-zugriffe")
                return
            raise ApiError(404, "Unbekannter API-Pfad", "not_found")

        if head == "campaigns":
            self.api_campaigns(method, parts[1:], who, bases)
            return

        if head == "links":
            if len(parts) == 1:
                if method == "GET":
                    slug = self.query.get("area")
                    if slug:
                        area = store.get_area(DB, slug)
                        if area is None:
                            raise ApiError(404, "Area unbekannt", "not_found")
                        since = str(self.query.get("updated_since") or "") or None
                        links = (store.list_links(DB, area=slug, updated_since=since) if who.manages(area)
                                 else store.list_links(DB, who.id, slug, updated_since=since))
                    elif who.is_platform:
                        links = store.list_links(DB, area=platform_area_slug() or "-",
                                                 updated_since=str(self.query.get("updated_since") or "") or None)
                        if who.source:
                            links = [l for l in links if (l.get("owner") or "") == who.source]
                    else:
                        links = store.list_links(DB) if who.is_admin and self.query.get("all") else store.list_links(DB, who.id)
                    ref = str(self.query.get("ref") or "")
                    if ref:
                        links = [l for l in links if l.get("ref") == ref]
                    areas = {a["slug"]: a for a in store.list_areas(DB)}
                    self.send_json(200, {"links": [link_json(l, bases, areas.get(l["area"])) for l in links]})
                    return
                if method == "POST":
                    self.api_create_link(who, self.read_json(), bases)
                    return
                raise ApiError(405, "Methode nicht erlaubt", "method")
            if parts[1] == "ref" and len(parts) == 3:
                # 0.10 (Vertrag 0.3): über das eigene Etikett lesen, anlegen oder
                # ändern (PUT = Upsert), löschen.
                ref = parts[2]
                if not store.valid_ref(ref):
                    raise ApiError(422, "ref: 1 bis 100 Zeichen aus A-Z, a-z, 0-9 und : . _ -", "validation")
                link = store.find_by_ref(DB, ref, who.source or "", who.id)
                area = store.get_area(DB, link["area"]) if link else None
                if link is not None and (area is None or not who.may_see(link, area)):
                    link = None
                if method == "PUT":
                    data = dict(self.read_json(), ref=ref)
                    if link is None:
                        self.api_create_link(who, data, bases)
                    else:
                        self.api_change_link(who, link, area, data, bases)
                    return
                if link is None:
                    raise ApiError(404, "Link unbekannt", "not_found")
                if method == "GET":
                    self.send_json(200, {"link": link_json(link, bases, area)})
                    return
                if method == "DELETE":
                    self.delete_link(link)
                    self.send_json(200, {"deleted": link["id"]})
                    return
                raise ApiError(405, "GET, PUT oder DELETE", "method")
            link = store.get_link(DB, parts[1])
            if link is None or link["deleted_at"]:
                raise ApiError(404, "Link unbekannt", "not_found")
            area = store.get_area(DB, link["area"])
            if area is None or not who.may_see(link, area):
                raise ApiError(404, "Link unbekannt", "not_found")
            sub = parts[2] if len(parts) > 2 else ""
            if not sub:
                if method == "GET":
                    self.send_json(200, {"link": link_json(link, bases, area)})
                    return
                if method in ("PATCH", "PUT"):
                    self.api_change_link(who, link, area, self.read_json(), bases)
                    return
                if method == "DELETE":
                    self.delete_link(link)
                    self.send_json(200, {"deleted": link["id"]})
                    return
                raise ApiError(405, "Methode nicht erlaubt", "method")
            if sub == "file":
                if method == "PUT":
                    self.attach_file(area, link)
                    return
                if method == "GET":
                    path = store.file_path(FILES_DIR, link)
                    if not path or not os.path.exists(path):
                        raise ApiError(404, "Keine Datei vorhanden", "not_found")
                    self.stream_file(link, path)
                    return
                if method == "DELETE":
                    store.remove_file(FILES_DIR, link["area"], link["id"])
                    store.clear_file(DB, link["id"])
                    if area["type"] == "upload_once":
                        store.update_link(DB, link["id"], {"state": "waiting", "received_at": None})
                    self.send_json(200, {"deleted": True})
                    return
                raise ApiError(405, "Methode nicht erlaubt", "method")
            if sub == "qr" and method == "GET":
                self.send_qr(link, self.pick_base(bases))
                return
            if sub == "stats" and method == "GET":
                self.send_json(200, {"link": link["id"], "stats": store.stats(DB, link_id=link["id"], days=self.days())})
                return
            if sub == "accesses" and method == "GET":
                self.send_accesses(store.accesses(DB, link_id=link["id"], limit=self.query.get("limit", 500),
                                                  offset=self.query.get("offset", 0)),
                                   f"{link['area']}-{link['key']}-zugriffe")
                return
            raise ApiError(404, "Unbekannter API-Pfad", "not_found")
        raise ApiError(404, "Unbekannter API-Pfad", "not_found")

    def api_campaigns(self, method, parts, who, bases):
        """/api/v1/campaigns — Kampagnen anlegen, lesen, ändern, löschen, zählen."""
        if not parts:
            if method == "GET":
                camps = store.list_campaigns(DB)
                if self.query.get("archived") in ("0", "false"):
                    camps = [c for c in camps if not c["archived"]]
                totals = store.rollup(store.list_campaigns(DB), store.campaign_counts(DB, self.days()))
                self.send_json(200, {"campaigns": [campaign_json(c, who, totals) for c in camps],
                                     "channels": store.CHANNELS})
                return
            if method == "POST":
                fields, errors = store.validate_campaign(DB, self.read_json())
                if errors:
                    raise ApiError(422, "; ".join(errors), "validation")
                c = store.create_campaign(DB, who.id, who.display or who.name, fields)
                self.send_json(201, {"campaign": campaign_json(c, who)})
                return
            raise ApiError(405, "Methode nicht erlaubt", "method")
        c = store.get_campaign(DB, parts[0])
        if c is None:
            raise ApiError(404, "Kampagne unbekannt", "not_found")
        sub = parts[1] if len(parts) > 1 else ""
        if not sub:
            if method == "GET":
                camps = store.list_campaigns(DB)
                totals = store.rollup(camps, store.campaign_counts(DB, self.days()))
                areas = {a["slug"]: a for a in store.list_areas(DB)}
                links = [l for l in store.campaign_links(DB, c["id"])
                         if areas.get(l["area"]) and who.may_see(l, areas[l["area"]])]
                self.send_json(200, {"campaign": campaign_json(c, who, totals),
                                     "links": [link_json(l, bases, areas.get(l["area"])) for l in links]})
                return
            if method in ("PATCH", "PUT"):
                if not who.may_edit_campaign(c):
                    raise ApiError(403, "Ändern darf, wer die Kampagne angelegt hat, und die Verwaltung", "forbidden")
                fields, errors = store.validate_campaign(DB, self.read_json(), existing=c)
                if errors:
                    raise ApiError(422, "; ".join(errors), "validation")
                self.send_json(200, {"campaign": campaign_json(store.update_campaign(DB, c["id"], fields), who)})
                return
            if method == "DELETE":
                if not who.may_edit_campaign(c):
                    raise ApiError(403, "Löschen darf, wer die Kampagne angelegt hat, und die Verwaltung", "forbidden")
                refusal = store.delete_campaign(DB, c["id"])
                if refusal:
                    raise ApiError(409, refusal, "not_empty")
                self.send_json(200, {"deleted": c["id"]})
                return
            raise ApiError(405, "Methode nicht erlaubt", "method")
        if sub == "stats" and method == "GET":
            st = store.campaign_stats(DB, c["id"], days=self.days())
            areas = {a["slug"]: a for a in store.list_areas(DB)}
            mine = {l["id"] for l in store.campaign_links(DB, c["id"])
                    if areas.get(l["area"]) and who.may_see(l, areas[l["area"]])}
            st["by_link"] = {k: v for k, v in st["by_link"].items() if k in mine}
            self.send_json(200, {"campaign": c["id"], "key": c["key"], "stats": st})
            return
        raise ApiError(404, "Unbekannter API-Pfad", "not_found")

    def api_create_link(self, who, data, bases):
        if who.is_platform and not data.get("area"):
            ensure_platform_area()
            data["area"] = platform_area_slug()
        area = store.get_area(DB, str(data.get("area") or ""))
        if area is None:
            raise ApiError(404, "Area unbekannt", "not_found")
        if not who.may_use(area):
            raise ApiError(403, "In dieser Area dürfen Sie keine Links anlegen", "forbidden")
        fields, key, pin, errors = prepare_link(who, area, data)
        if errors:
            raise ApiError(422, "; ".join(errors), "validation")
        if self.ref_taken(who, fields, bases):
            return
        link = store.create_link(DB, APP_SECRET, area, who.id, who.display or who.name, fields, key, pin)
        out = link_json(link, bases, area)
        if who.is_platform:
            # RFC-0144 §2: Adresse und QR-Code in einem Ruf zurück
            out["qr_svg"] = qr.svg(qr.encode(out["url"]), 8)
        self.send_json(201, {"link": out})

    def api_change_link(self, who, link, area, data, bases):
        fields, _, pin, errors = prepare_link(who, area, data, existing=link)
        if errors:
            raise ApiError(422, "; ".join(errors), "validation")
        if self.ref_taken(who, fields, bases, link):
            return
        if "pin" in data:
            store.set_pin(DB, APP_SECRET, link["id"], pin or None)
        link = store.update_link(DB, link["id"], fields)
        self.send_json(200, {"link": link_json(link, bases, area)})

    def ref_taken(self, who, fields, bases, existing=None):
        """409 mit dem Link, der das Etikett schon trägt -- dann True."""
        other = ref_holder(who, fields, existing)
        if other is None:
            return False
        self.send_json(409, {"error": {"message": "ref: schon vergeben", "code": "ref_taken"},
                             "link": link_json(other, bases, store.get_area(DB, other["area"]))})
        return True

    def send_qr(self, link, base):
        """QR-Code der öffentlichen Adresse: ?format=png|svg, ?scale=2..32 (Pixel je Modul),
        ?host=… wählt eine der eingetragenen Adressen, ?download=1 liefert ihn als Datei
        <area>-<key>.<format>."""
        url = f"{base}/{link['area']}/{link['key']}"
        fmt = str(self.query.get("format", "png")).lower()
        if fmt not in ("png", "svg"):
            raise ApiError(422, "format muss png oder svg sein", "validation")
        try:
            scale = max(2, min(32, int(self.query.get("scale", 8))))
        except (TypeError, ValueError):
            raise ApiError(422, "scale muss eine Zahl sein", "validation")
        matrix = qr.encode(url)
        extra = [("Cache-Control", "private, max-age=3600")]
        if self.query.get("download"):
            extra.append(("Content-Disposition", f'attachment; filename="{link["area"]}-{link["key"]}.{fmt}"'))
        if fmt == "svg":
            self.send_bytes(200, qr.svg(matrix, scale).encode("utf-8"), "image/svg+xml; charset=utf-8", extra)
        else:
            self.send_bytes(200, qr.png(matrix, scale), "image/png", extra)

    def need_admin(self, who):
        if not who.is_admin:
            raise ApiError(403, "Nur für die Rolle admin", "forbidden")

    def days(self):
        try:
            return max(1, min(3650, int(self.query.get("days", 30))))
        except ValueError:
            return 30

    def send_accesses(self, rows, name):
        if self.query.get("format") == "csv":
            buf = io.StringIO()
            w = csv.writer(buf, delimiter=";")
            w.writerow(["ts", "area", "link_id", "result", "ip", "ua_class", "browser", "os", "lang", "referer", "ua"])
            for r in rows:
                w.writerow([r["ts"], r["area"], r["link_id"] or "", r["result"], r["ip"] or "", r["ua_class"] or "",
                            r["browser"] or "", r["os"] or "", r["lang"] or "", r["referer"] or "", r["ua"] or ""])
            self.send_bytes(200, ("﻿" + buf.getvalue()).encode("utf-8"), "text/csv; charset=utf-8",
                            [("Content-Disposition", f'attachment; filename="{name}.csv"'), ("Cache-Control", "no-store")])
            return
        self.send_json(200, {"accesses": rows})

    def attach_file(self, area, link):
        """Datei an einen Download-Link hängen (Besitzer oder Verantwortlicher)."""
        if area["type"] not in ("download_once", "download_window"):
            self.drain()
            raise ApiError(409, "Nur Download-Links tragen eine Datei", "type")
        length = self.content_length()
        limit = min(area["max_file_mb"], MAX_UPLOAD_MB) * 1024 * 1024
        name = store.safe_filename(urllib.parse.unquote(self.headers.get("X-File-Name", "")))
        if length <= 0:
            self.drain()
            raise ApiError(411, "Content-Length fehlt oder ist null", "length_required")
        if length > limit:
            self.drain()
            raise ApiError(413, f"Die Datei ist zu groß (höchstens {limit // (1024 * 1024)} MB).", "too_large")
        if not store.extension_allowed(area, name):
            self.drain()
            raise ApiError(415, "Diese Dateiendung ist in der Area nicht erlaubt.", "extension")
        self.body_done = True
        try:
            sha, size = store.write_stream(FILES_DIR, area["slug"], link["id"], self.rfile, length)
        except (IOError, OSError) as e:
            raise ApiError(400, f"Die Übertragung war unvollständig: {e}", "incomplete")
        store.set_file(DB, link["id"], name, size, sha, self.headers.get("Content-Type") or "application/octet-stream")
        self.send_json(201, {"link": link_json(store.get_link(DB, link["id"]), self.bases(), area)})

    def delete_link(self, link):
        store.remove_file(FILES_DIR, link["area"], link["id"])
        store.soft_delete_link(DB, link["id"])

    # ============================================================== manage

    def page_who(self):
        who = Who(self.headers)
        if not who.known:
            self.drain()
            self.send_html(401, ui.public_page("Keine Identität",
                                               '<div class="card"><h1>Keine Identität</h1><p>Die Plattform hat keine '
                                               'Benutzerangaben mitgegeben. Diese Seite gehört hinter eine angemeldete Route.</p></div>'))
            return None
        store.touch_user(DB, who.id, who.name, who.display)
        return who

    def nav(self, who, on):
        """Die eine Reiterleiste: was die Rolle nutzen kann, Verwaltung zuletzt."""
        items = [("/manage", "Meine Links", on == "manage"),
                 ("/manage/campaigns", "Kampagnen", on == "campaigns")]
        if who.is_keyuser:
            items.append(("/manage/areas", "Areas", on == "areas"))
        if who.is_admin:
            items.append(("/admin", "Verwaltung", on == "admin"))
        return items

    def params(self):
        return {k: [v] for k, v in self.query.items()}

    def manage(self, method, parts):
        who = self.page_who()
        if who is None:
            return
        base = self.base_url()
        if not parts:
            if method == "GET":
                self.send_html(200, self.manage_page(who, base, notice=self.query.get("ok", "")))
                return
            self.drain()
            self.send_html(405, ui.page("Nicht erlaubt", "<p>Methode nicht erlaubt.</p>", who, VERSION, self.nav(who, "manage")))
            return
        if parts == ["new"] and method == "GET":
            pre = {"campaign": self.query.get("campaign", ""), "channel": self.query.get("channel", "")}
            self.send_html(200, self.new_link_page(who, data=pre))
            return
        if parts[0] == "campaigns":
            self.manage_campaigns(method, parts[1:], who)
            return
        if parts[0] == "links":
            if len(parts) == 1 and method == "POST":
                self.manage_create(who, base)
                return
            if len(parts) == 2:
                link = store.get_link(DB, parts[1])
                area = store.get_area(DB, link["area"]) if link and not link["deleted_at"] else None
                if link is None or area is None or not who.may_see(link, area):
                    self.drain()
                    self.send_html(404, ui.page("Nicht gefunden", ui.af.back("/manage", "Zu meinen Links")
                                                + ui.af.card("", "<h1>Diesen Link gibt es nicht</h1>"),
                                                who, VERSION, self.nav(who, "manage")))
                    return
                if method == "GET":
                    self.send_html(200, self.link_page(who, link, area, base, notice=self.query.get("ok", "")))
                    return
                if method == "POST":
                    self.manage_link_action(who, link, area, base)
                    return
        if parts[0] == "areas" and method == "GET":
            self.send_html(200, self.areas_page(who, base, parts[1] if len(parts) > 1 else ""))
            return
        self.drain()
        self.send_html(404, ui.page("Nicht gefunden", ui.af.card("", "<h1>Hier ist nichts</h1>"), who, VERSION, self.nav(who, "manage")))

    def usable_areas(self, who):
        return [a for a in store.list_areas(DB) if who.may_use(a)]

    def no_area_card(self):
        return ui.af.card("Noch keine Area, in der Sie Links anlegen dürfen",
                          '<p class="oaap-muted">Areas legt die Verwaltung an. Fragen Sie dort nach.</p>',
                          "oaap-warn")

    def new_link_form(self, who, areas, data=None):
        data = data or {}
        if not areas:
            return self.no_area_card()
        opts = "".join(
            f'<option value="{esc(a["slug"])}" data-type="{esc(a["type"])}" data-custom="{1 if a["custom_keys"] and who.manages(a) else 0}" '
            f'data-pin="{1 if a["pin_required"] else 0}" {"selected" if data.get("area") == a["slug"] else ""}>'
            f'{esc(a["slug"])} — {esc(a["title"] or a["type_label"])} ({esc(a["type_label"])})</option>'
            for a in areas)
        return f"""<div class="oaap-card">
  <form class="ww-grid" method="post" action="/manage/links" id="newlink">
    <div><label>Area</label><select name="area" id="area">{opts}</select></div>
    <div data-for="custom"><label>Wunsch-Key (leer = erzeugen)</label><input type="text" name="key" maxlength="8" value="{esc(data.get("key", ""))}"></div>
    <div class="wide"><label>Titel (nur für Sie sichtbar)</label><input type="text" name="title" maxlength="200" value="{esc(data.get("title", ""))}"></div>
    <div class="wide" data-for="redirect"><label>Ziel-URL</label><input type="url" name="target_url" value="{esc(data.get("target_url", ""))}" placeholder="https://…"></div>
    <div><label>Kampagne</label><select name="campaign">{campaign_options(data.get("campaign", ""))}</select></div>
    <div><label>Kanal</label><select name="channel">{channel_options(data.get("channel", ""))}</select></div>
    <div data-for="pin"><label>PIN (optional)</label><input type="password" name="pin" autocomplete="new-password"></div>
    <div><label>Gültig bis (leer = Vorgabe der Area)</label><input type="datetime-local" name="expires_at" value="{esc(data.get("expires_at", ""))}"></div>
    <div data-for="from"><label>Gültig ab (leer = sofort)</label><input type="datetime-local" name="valid_from" value="{esc(data.get("valid_from", ""))}"></div>
    <div class="wide" data-for="redirect"><label>Seite vor Beginn und nach Ablauf (leer = „Hier ist nichts“)</label><input type="url" name="fallback_url" value="{esc(data.get("fallback_url", ""))}" placeholder="https://…"></div>
    <div data-for="download"><label>Download bis</label><input type="datetime-local" name="valid_until" value="{esc(data.get("valid_until", ""))}"></div>
    <div data-for="download_window"><label>Höchstzahl Downloads (leer = unbegrenzt)</label><input type="number" name="max_downloads" min="1" value="{esc(data.get("max_downloads", ""))}"></div>
    <div class="wide"><label>Notiz</label><input type="text" name="note" maxlength="2000" value="{esc(data.get("note", ""))}"></div>
    <div><button type="submit" class="primary">Anlegen</button></div>
  </form>
  <p class="oaap-muted" style="margin-top:.8rem">Die Datei für einen Download-Link hängen Sie nach dem Anlegen an.</p>
</div>
<script>
(function(){{
  var sel=document.getElementById('area'),form=document.getElementById('newlink');
  function show(){{
    var o=sel.options[sel.selectedIndex]; if(!o) return;
    var t=o.getAttribute('data-type'),custom=o.getAttribute('data-custom')==='1';
    form.querySelectorAll('[data-for]').forEach(function(el){{
      var f=el.getAttribute('data-for'),on=false;
      if(f==='custom') on=custom;
      else if(f==='pin') on=t!=='pixel';
      else if(f==='download') on=(t==='download_once'||t==='download_window');
      else if(f==='from') on=(t==='download_once'||t==='download_window'||t==='redirect');
      else on=(f===t);
      el.style.display=on?'':'none';
    }});
  }}
  sel.addEventListener('change',show); show();
}})();
</script>"""

    def new_link_page(self, who, errors=(), data=None):
        """Die Dialogseite „Neuer Link“."""
        body = (ui.af.back("/manage", "Zu meinen Links") + ui.af.pagehead("Neuer Link")
                + ui.errors_card(errors) + self.new_link_form(who, self.usable_areas(who), data))
        return ui.page("Neuer Link", body, who, VERSION, self.nav(who, "manage"))

    def links_report(self, links, areas, base_path, show_owner=False, empty_text="Noch keine Links."):
        """Der Listenbericht der Links: Suche, Area, Status, Sortierung, Blättern."""
        ts = store.now_iso()
        q = ui.af.Query(self.params(), filters=("area", "status"), default_sort="-angelegt")
        rows = [l for l in links
                if (not q.filters["area"] or l["area"] == q.filters["area"])
                and (not q.filters["status"] or ui.link_status(l, ts)[0] == q.filters["status"])]

        def row(l):
            a = areas.get(l["area"])
            return (f'<tr><td><a href="/manage/links/{esc(l["id"])}"><code>{esc(l["area"])}/{esc(l["key"])}</code></a></td>'
                    f'<td class="oaap-minor">{esc(a["type_label"] if a else l["area"])}</td>'
                    f'<td>{esc(l["title"] or "")}</td>'
                    f'<td>{ui.status_badge(l, ts)}</td>'
                    f'<td class="oaap-num">{l["hit_count"]}</td>'
                    + (f'<td>{esc(l["created_by_name"])}</td>' if show_owner else "")
                    + f'<td class="oaap-muted oaap-minor">{ui.fmt_dt(l["created_at"], TZ)}</td></tr>')
        cols = [("Link", "link", lambda l: f'{l["area"]}/{l["key"]} {l.get("target_url") or ""}', ""),
                ("Typ", "typ", lambda l: (areas.get(l["area"]) or {}).get("type_label", ""), "oaap-minor"),
                ("Titel", "titel", lambda l: l["title"] or "", ""),
                ("Status", "status", lambda l: ui.link_status(l, ts)[1], ""),
                ("Zugriffe", "zugriffe", lambda l: l["hit_count"], "oaap-num")]
        if show_owner:
            cols.append(("Von", "von", lambda l: l["created_by_name"] or "", ""))
        cols.append(("Angelegt", "angelegt", lambda l: l["created_at"] or "", "oaap-minor"))
        slugs = sorted({l["area"] for l in links})
        choices = ([("area", "Area", [(s, s) for s in slugs])] if len(slugs) > 1 and not show_owner else [])
        choices.append(("status", "Status", ui.STATUS_CHOICES))
        return ui.af.list_report(q, rows, cols, row, base=base_path + "?", noun="Links",
                                 empty_text=empty_text, choices=choices,
                                 placeholder="Key, Titel, Ziel …")

    def manage_page(self, who, base, errors=(), data=None, notice=""):
        areas = {a["slug"]: a for a in store.list_areas(DB)}
        usable = self.usable_areas(who)
        links = store.list_links(DB, who.id)
        action = '<a class="oaap-btn primary" href="/manage/new">Neuer Link</a>' if usable else ""
        body = ui.af.pagehead("Meine Links", action) + ui.notice_card(notice) + ui.errors_card(errors)
        if not usable and not links:
            body += self.no_area_card()
        body += self.links_report(links, areas, "/manage",
                                  empty_text="Noch keine Links. <a href=\"/manage/new\">Neuer Link</a> "
                                             "legt den ersten an." if usable else "Noch keine Links.")
        return ui.page("Meine Links", body, who, VERSION, self.nav(who, "manage"))

    def manage_create(self, who, base):
        form = self.read_form()
        area = store.get_area(DB, form.get("area", ""))
        if area is None or not who.may_use(area):
            self.send_html(403, self.new_link_page(who, ["In dieser Area dürfen Sie keine Links anlegen."], form))
            return
        fields, key, pin, errors = prepare_link(who, area, form)
        if errors:
            self.send_html(422, self.new_link_page(who, errors, form))
            return
        link = store.create_link(DB, APP_SECRET, area, who.id, who.display or who.name, fields, key, pin)
        self.redirect(f"/manage/links/{link['id']}?ok=" + urllib.parse.quote("Link angelegt."))

    def link_page(self, who, link, area, base, notice="", errors=()):
        ts = store.now_iso()
        bases = self.bases()
        chosen = self.pick_base(bases, strict=False)
        url = f"{chosen}/{link['area']}/{link['key']}"
        t = area["type"]
        path = store.file_path(FILES_DIR, link)
        present = bool(path and os.path.exists(path))
        rows = [("Typ", esc(area["type_label"])), ("Status", ui.status_badge(link, ts)),
                ("Angelegt", f'{ui.fmt_dt(link["created_at"], TZ)} von {esc(link["created_by_name"])}'),
                ("Gültig bis", ui.fmt_dt(link["expires_at"], TZ) or '<span class="oaap-muted">unbegrenzt</span>'),
                ("PIN", "ja" if link["has_pin"] else "nein"),
                ("Zugriffe", f'{link["hit_count"]}' + (f', zuletzt {ui.fmt_dt(link["last_hit_at"], TZ)}' if link["last_hit_at"] else ""))]
        if t == "redirect":
            rows.append(("Ziel", f'<a href="{esc(link["target_url"] or "")}" rel="noopener">{esc(link["target_url"] or "")}</a>'))
            if link.get("valid_from"):
                rows.append(("Gültig ab", ui.fmt_dt(link["valid_from"], TZ)))
            fb = link.get("fallback_url")
            rows.append(("Vor Beginn, nach Ablauf",
                         f'<a href="{esc(fb)}" rel="noopener">{esc(fb)}</a>' if fb
                         else '<span class="oaap-muted">„Hier ist nichts“ (404)</span>'))
        if link.get("ref"):
            rows.append(("Etikett", f'<code>{esc(link["ref"])}</code>'))
        if t in ("download_once", "download_window", "upload_once"):
            if link["file_name"]:
                rows.append(("Datei", f'{esc(link["file_name"])} · {ui.fmt_size(link["file_size"])} · <code>{esc(link["file_sha256"] or "")}</code>'
                             + ("" if present else " " + ui.af.badge("Bytes entfernt"))))
            else:
                rows.append(("Datei", '<span class="oaap-muted">noch keine</span>'))
        if t in ("download_once", "download_window"):
            rows.append(("Downloads", f'{link["download_count"]} / {link["max_downloads"] if link["max_downloads"] is not None else "unbegrenzt"}'))
            rows.append(("Zeitraum", f'{ui.fmt_dt(link["valid_from"], TZ) or "sofort"} bis {ui.fmt_dt(link["valid_until"], TZ) or "offen"}'))
        if t == "upload_once":
            rows.append(("Eingang", ui.fmt_dt(link["received_at"], TZ) or '<span class="oaap-muted">wartet</span>'))
        camp = campaign_brief(link.get("campaign_id"))
        if camp or link.get("channel"):
            text = (f'<a href="/manage/campaigns/{esc(camp["id"])}">{esc(" › ".join(camp["path"]))}</a>'
                    if camp else '<span class="oaap-muted">keine</span>')
            if link.get("channel"):
                text += f' · Kanal {esc(store.CHANNELS.get(link["channel"], link["channel"]))}'
            rows.append(("Kampagne", text))
        if link["note"]:
            rows.append(("Notiz", esc(link["note"])))
        details = '<dl class="oaap-kv">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"

        qr_api = f"/api/v1/links/{esc(link['id'])}/qr"
        hq = "&amp;host=" + esc(urllib.parse.quote(chosen.split("://", 1)[1])) if len(bases) > 1 else ""
        qrbox = "" if t == "pixel" else f"""<div class="ww-qrbox">
    <img src="{qr_api}?format=svg&amp;scale=4{hq}" alt="QR-Code zu {esc(url)}" width="132" height="132">
    QR-Code: <a href="{qr_api}?format=png&amp;scale=10&amp;download=1{hq}">PNG</a> · <a href="{qr_api}?format=svg&amp;download=1{hq}">SVG</a></div>"""
        chips = ""
        cur = ' aria-current="true"'
        if len(bases) > 1:
            chips = '<p class="ww-row"><span class="oaap-muted">Adresse:</span>' + "".join(
                f'<a class="oaap-btn{" primary" if b == chosen else ""}"{cur if b == chosen else ""} '
                f'href="/manage/links/{esc(link["id"])}?host={esc(urllib.parse.quote(b.split("://", 1)[1]))}">{esc(b.split("://", 1)[1])}</a>'
                for b in bases) + "</p>"
        title = link["title"] or (link["area"] + "/" + link["key"])
        body = ui.af.back("/manage", "Zu meinen Links") + ui.notice_card(notice) + ui.errors_card(errors)
        body += f"""<div class="oaap-card">{qrbox}
  <div class="oaap-objhead"><h1>{esc(title)}</h1></div>
  {chips}<p class="ww-linkurl"><a href="{esc(url)}" target="_blank" rel="noopener" id="theurl">{esc(url)}</a>
    <button type="button" onclick="navigator.clipboard.writeText(document.getElementById('theurl').textContent).then(function(){{document.getElementById('copied').textContent='kopiert';}})">Kopieren</button>
    <span id="copied" class="oaap-muted"></span></p>
  {"<p class='oaap-muted'>Als Bild einbetten: <code>&lt;img src=&quot;" + esc(url) + ".gif&quot; width=&quot;1&quot; height=&quot;1&quot; alt=&quot;&quot;&gt;</code></p>" if t == "pixel" else ""}
  {details}
</div>"""

        # Datei anhängen / holen
        if t in ("download_once", "download_window"):
            body += f"""<div class="oaap-card">
  <h2>Datei</h2>
  <p class="oaap-muted">Höchstens {min(area["max_file_mb"], MAX_UPLOAD_MB)} MB{(" · erlaubt: " + esc(area["allowed_extensions"].replace(",", ", "))) if area["allowed_extensions"] else ""}. Eine neue Datei ersetzt die alte.</p>
  <div class="ww-row"><input type="file" id="file"><button type="button" id="go">Anhängen</button></div>
  <progress id="prog" value="0" max="100" hidden></progress><p id="msg" class="oaap-muted"></p>
  {("<p><a class='oaap-btn' href='/api/v1/links/" + esc(link["id"]) + "/file'>Datei herunterladen</a></p>") if present else ""}
</div>
<script>
(function(){{
  var f=document.getElementById('file'),b=document.getElementById('go'),p=document.getElementById('prog'),m=document.getElementById('msg');
  b.onclick=function(){{
    if(!f.files.length){{m.textContent='Bitte zuerst eine Datei wählen.';return;}}
    var file=f.files[0],x=new XMLHttpRequest(); x.open('PUT','/api/v1/links/{esc(link["id"])}/file');
    x.setRequestHeader('X-File-Name',encodeURIComponent(file.name));
    x.upload.onprogress=function(e){{if(e.lengthComputable){{p.hidden=false;p.value=100*e.loaded/e.total;}}}};
    x.onload=function(){{ if(x.status===201) location.reload(); else {{ var d={{}}; try{{d=JSON.parse(x.responseText)}}catch(e){{}} m.textContent=(d.error&&d.error.message)||('Fehler '+x.status); b.disabled=false; }} }};
    b.disabled=true; x.send(file);
  }};
}})();
</script>"""
        if t == "upload_once" and present:
            body += ui.af.card("Eingegangene Datei",
                               f'<p><a class="oaap-btn primary" href="/api/v1/links/{esc(link["id"])}/file">{esc(link["file_name"])} herunterladen</a></p>')

        # Aktionen
        toggle = ("enable", "Wieder aktivieren") if link["disabled"] else ("disable", "Deaktivieren")
        edit_fields = f"""<div class="wide"><label>Titel</label><input type="text" name="title" maxlength="200" value="{esc(link["title"])}"></div>
    <div class="wide"><label>Notiz</label><input type="text" name="note" maxlength="2000" value="{esc(link["note"])}"></div>
    <div><label>Gültig bis</label><input type="datetime-local" name="expires_at" value="{ui.dt_input(link["expires_at"], TZ)}"></div>
    <div><label>Kampagne</label><select name="campaign">{campaign_options(link.get("campaign_id") or "", link.get("campaign_id") or "")}</select></div>
    <div><label>Kanal</label><select name="channel">{channel_options(link.get("channel") or "")}</select></div>"""
        if t == "redirect":
            edit_fields += (f'<div class="wide"><label>Ziel-URL</label><input type="url" name="target_url" value="{esc(link["target_url"] or "")}"></div>'
                            f'<div><label>Gültig ab</label><input type="datetime-local" name="valid_from" value="{ui.dt_input(link.get("valid_from"), TZ)}"></div>'
                            f'<div class="wide"><label>Seite vor Beginn und nach Ablauf</label><input type="url" name="fallback_url" value="{esc(link.get("fallback_url") or "")}"></div>')
        if t in ("download_once", "download_window"):
            edit_fields += (f'<div><label>Download ab</label><input type="datetime-local" name="valid_from" value="{ui.dt_input(link["valid_from"], TZ)}"></div>'
                            f'<div><label>Download bis</label><input type="datetime-local" name="valid_until" value="{ui.dt_input(link["valid_until"], TZ)}"></div>')
        if t == "download_window":
            edit_fields += f'<div><label>Höchstzahl Downloads</label><input type="number" name="max_downloads" min="1" value="{esc(str(link["max_downloads"] or ""))}"></div>'
        pin_form = "" if t == "pixel" else f"""<form method="post" class="ww-grid" style="margin-top:1rem">
    <input type="hidden" name="_action" value="pin">
    <div><label>PIN setzen (leer = PIN entfernen)</label><input type="password" name="pin" autocomplete="new-password"></div>
    <div><button type="submit">PIN speichern</button></div></form>"""
        body += f"""<div class="oaap-card">
  <h2>Bearbeiten</h2>
  <form method="post" class="ww-grid"><input type="hidden" name="_action" value="edit">{edit_fields}<div><button type="submit" class="primary">Speichern</button></div></form>
  {pin_form}
  <div class="ww-row" style="margin-top:1rem">
    <form method="post"><input type="hidden" name="_action" value="{toggle[0]}"><button type="submit">{toggle[1]}</button></form>
    <form method="post" onsubmit="return confirm('Diesen Link endgültig löschen? Die Datei geht mit.')"><input type="hidden" name="_action" value="delete"><button type="submit" class="danger">Löschen</button></form>
  </div>
</div>"""
        body += self.stats_cards(store.stats(DB, link_id=link["id"], days=30), f"/api/v1/links/{link['id']}/accesses?format=csv&limit=5000",
                                 store.accesses(DB, link_id=link["id"], limit=50), area)
        return ui.page(title, body, who, VERSION, self.nav(who, "manage"),
                       obj=f"Link:{link['area']}/{link['key']}", obj_title=title)

    def stats_cards(self, st, csv_url, recent, area):
        level = area["log_level"]
        hint = {"count": "Diese Area zählt nur; Einzelzugriffe werden nicht gespeichert.",
                "minimal": "Diese Area speichert Zeitpunkt und Ergebnis.",
                "anonymous": "Diese Area speichert Herkunft und Gerät, aber keine Adresse.",
                "standard": "Diese Area speichert gekürzte Adressen und Geräteklassen.",
                "full": "Diese Area speichert alles, was der Client mitschickt."}[level]
        if level == "count":
            return ui.af.card("Statistik", f'<p class="oaap-muted">{esc(hint)}</p>')
        inner = f"""<p class="oaap-muted">{esc(hint)} Aufbewahrung {area["log_retention_days"]} Tage. <a href="{esc(csv_url)}">Als CSV</a></p>
  <div class="ww-stats">
    <div><h3>Ergebnisse</h3>{ui.bars(st["by_result"], label_map=ui.RESULT_LABELS)}</div>
    <div><h3>Letzte 30 Tage</h3>{ui.day_table(st["by_day"])}</div>"""
        if level in ("anonymous", "standard", "full"):
            inner += f"""<div><h3>Geräte</h3>{ui.bars(st["by_class"], label_map={"desktop": "Desktop", "mobile": "Mobil", "bot": "Automat/Vorschau", "unknown": "unbekannt"})}</div>
    <div><h3>Browser</h3>{ui.bars(st["by_browser"])}</div>
    <div><h3>Betriebssystem</h3>{ui.bars(st["by_os"])}</div>
    <div><h3>Sprache</h3>{ui.bars(st["by_lang"])}</div>
    <div><h3>Herkunft (Referer)</h3>{ui.bars({r["referer"]: r["n"] for r in st["top_referers"]})}</div>"""
        inner += "</div>"
        body = ui.af.card("Statistik", inner)
        if recent:
            rows = [f'<tr><td>{ui.fmt_dt(r["ts"], TZ)}</td><td>{esc(ui.RESULT_LABELS.get(r["result"], r["result"]))}</td>'
                    f'<td class="oaap-minor">{esc(r["ip"] or "")}</td><td>{esc(r["ua_class"] or "")} {esc(r["browser"] or "")} {esc(r["os"] or "")}</td>'
                    f'<td class="oaap-minor">{esc(r["lang"] or "")}</td><td class="oaap-minor">{esc(r["referer"] or "")}</td></tr>' for r in recent]
            body += ui.af.card(f"Letzte Zugriffe ({len(recent)})", ui.af.table(
                '<th>Zeit</th><th>Ergebnis</th><th class="oaap-minor">Adresse</th><th>Gerät</th>'
                '<th class="oaap-minor">Sprache</th><th class="oaap-minor">Herkunft</th>', rows)
                + f'<p class="oaap-muted">Alle Zugriffe: <a href="{esc(csv_url)}">als CSV</a>.</p>')
        return body

    def manage_link_action(self, who, link, area, base):
        form = self.read_form()
        action = form.get("_action", "")
        if action == "delete":
            self.delete_link(link)
            self.redirect("/manage?ok=" + urllib.parse.quote("Link gelöscht."))
            return
        if action in ("disable", "enable"):
            store.update_link(DB, link["id"], {"disabled": 1 if action == "disable" else 0})
            self.redirect(f"/manage/links/{link['id']}?ok=" + urllib.parse.quote("Gespeichert."))
            return
        if action == "pin":
            pin = form.get("pin", "").strip()
            if pin and len(pin) < area["pin_min_length"]:
                self.send_html(422, self.link_page(who, link, area, base, errors=[f"PIN: mindestens {area['pin_min_length']} Zeichen"]))
                return
            store.set_pin(DB, APP_SECRET, link["id"], pin or None)
            self.redirect(f"/manage/links/{link['id']}?ok=" + urllib.parse.quote("PIN gesetzt." if pin else "PIN entfernt."))
            return
        if action == "edit":
            fields, _, _, errors = prepare_link(who, area, {k: v for k, v in form.items() if k != "pin"}, existing=link)
            if errors:
                self.send_html(422, self.link_page(who, link, area, base, errors=errors))
                return
            store.update_link(DB, link["id"], fields)
            self.redirect(f"/manage/links/{link['id']}?ok=" + urllib.parse.quote("Gespeichert."))
            return
        self.send_html(400, self.link_page(who, link, area, base, errors=["Unbekannte Aktion."]))

    # ----------------------------------------------------------- Kampagnen

    def manage_campaigns(self, method, parts, who):
        if not parts:
            if method == "GET":
                self.send_html(200, self.campaigns_page(who, notice=self.query.get("ok", "")))
                return
            if method == "POST":
                form = self.read_form()
                fields, errors = store.validate_campaign(DB, form)
                if errors:
                    self.send_html(422, self.campaigns_page(who, errors=errors, data=form))
                    return
                c = store.create_campaign(DB, who.id, who.display or who.name, fields)
                self.redirect(f"/manage/campaigns/{c['id']}?ok=" + urllib.parse.quote("Kampagne angelegt."))
                return
        elif len(parts) == 1:
            c = store.get_campaign(DB, parts[0])
            if c is not None:
                if method == "GET":
                    self.send_html(200, self.campaign_page(who, c, notice=self.query.get("ok", "")))
                    return
                if method == "POST":
                    self.campaign_action(who, c)
                    return
        self.drain()
        self.send_html(404, ui.page("Nicht gefunden", ui.af.back("/manage/campaigns", "Zu den Kampagnen")
                                    + ui.af.card("", "<h1>Diese Kampagne gibt es nicht</h1>"),
                                    who, VERSION, self.nav(who, "campaigns")))

    def campaign_form(self, data, existing=None):
        data = data or {}
        val = lambda k: esc(str(data.get(k, (existing or {}).get(k) or "") or ""))  # noqa: E731
        parent = data.get("parent", (existing or {}).get("parent_id") or "")
        opts = '<option value="">— oberste Ebene —</option>' + "".join(
            f'<option value="{esc(c["id"])}"{" selected" if parent in (c["id"], c["key"]) else ""}>'
            f'{"&nbsp;&nbsp;" * (c["depth"] - 1)}{esc(c["title"])}</option>'
            for c in store.list_campaigns(DB)
            if c["depth"] < store.CAMPAIGN_DEPTH and not c["archived"]
            and not (existing and c["id"] in store.subtree_ids(DB, existing["id"])))
        key = ("" if existing else
               f'<div><label>Kurzname (leer = aus dem Titel)</label><input type="text" name="key" maxlength="{store.CAMPAIGN_KEY_MAX}" '
               f'pattern="[a-z0-9][a-z0-9-]*" value="{val("key")}"></div>')
        action = "edit" if existing else ""
        return f"""<form method="post" class="ww-grid"{' action="/manage/campaigns"' if not existing else ""}>
    {'<input type="hidden" name="_action" value="' + action + '">' if action else ""}
    <div class="wide"><label>Titel</label><input type="text" name="title" maxlength="120" required value="{val("title")}"></div>
    {key}
    <div><label>Gehört zu</label><select name="parent">{opts}</select></div>
    <div><label>Beginn</label><input type="date" name="starts_on" value="{val("starts_on")}"></div>
    <div><label>Ende</label><input type="date" name="ends_on" value="{val("ends_on")}"></div>
    <div class="wide"><label>Beschreibung</label><input type="text" name="description" maxlength="2000" value="{val("description")}"></div>
    <div><button type="submit" class="primary">{"Speichern" if existing else "Anlegen"}</button></div>
  </form>"""

    def campaigns_page(self, who, errors=(), data=None, notice=""):
        camps = store.list_campaigns(DB)
        totals = store.rollup(camps, store.campaign_counts(DB, 30))
        show_all = self.query.get("alle") == "1"
        rows = []
        for c in camps:
            if c["archived"] and not show_all:
                continue
            t = totals[c["id"]]
            span = " – ".join(x for x in (ui.fmt_day(c["starts_on"]), ui.fmt_day(c["ends_on"])) if x)
            rows.append(f'<tr><td style="padding-left:{0.4 + 1.2 * (c["depth"] - 1):.1f}rem">'
                        f'<a href="/manage/campaigns/{esc(c["id"])}">{esc(c["title"])}</a>'
                        + (" " + ui.af.badge("archiviert") if c["archived"] else "") + "</td>"
                        f'<td class="oaap-minor"><code>{esc(c["key"])}</code></td>'
                        f'<td class="oaap-minor">{esc(span)}</td>'
                        f'<td class="oaap-num">{t["links"]}</td><td class="oaap-num">{t["recent"]}</td>'
                        f'<td class="oaap-num">{t["hits"]}</td></tr>')
        table = ui.af.table('<th>Kampagne</th><th class="oaap-minor">Kurzname</th><th class="oaap-minor">Zeitraum</th>'
                            '<th class="oaap-num">Links</th><th class="oaap-num">Aufrufe 30 Tage</th>'
                            '<th class="oaap-num">Zugriffe gesamt</th>', rows,
                            empty_text="Noch keine Kampagne. Legen Sie unten die erste an.")
        n_arch = sum(1 for c in camps if c["archived"])
        toggle = ""
        if n_arch:
            toggle = (f'<p class="oaap-muted"><a href="/manage/campaigns">Archivierte ausblenden</a></p>' if show_all else
                      f'<p class="oaap-muted"><a href="/manage/campaigns?alle=1">{n_arch} archivierte zeigen</a></p>')
        body = (ui.af.pagehead("Kampagnen") + ui.notice_card(notice) + ui.errors_card(errors)
                + ui.af.card("", '<p class="oaap-muted">Eine Kampagne bündelt Links — etwa alle Plakate, Posts und '
                             'Newsletter eines Festes. Kampagnen lassen sich verschachteln (höchstens '
                             f'{store.CAMPAIGN_DEPTH} Ebenen); gezählt wird über alle Ebenen darunter.</p>' + table + toggle)
                + ui.af.card("Neue Kampagne", self.campaign_form(data)))
        return ui.page("Kampagnen", body, who, VERSION, self.nav(who, "campaigns"))

    def campaign_page(self, who, c, errors=(), notice=""):
        st = store.campaign_stats(DB, c["id"], days=30)
        camps = {x["id"]: x for x in store.list_campaigns(DB)}
        areas = {a["slug"]: a for a in store.list_areas(DB)}
        crumbs = " › ".join(
            f'<a href="/manage/campaigns/{esc(cid)}">{esc(camps[cid]["title"])}</a>'
            for cid in self._ancestors(c, camps))
        span = " – ".join(x for x in (ui.fmt_day(c["starts_on"]), ui.fmt_day(c["ends_on"])) if x)
        kv = [("Kurzname", f'<code>{esc(c["key"])}</code>'),
              ("Zeitraum", esc(span) or '<span class="oaap-muted">offen</span>'),
              ("Angelegt", f'{ui.fmt_dt(c["created_at"], TZ)} von {esc(c["created_by_name"])}'),
              ("Links", f'{st["links"]} (über alle Ebenen)'),
              ("Aufrufe 30 Tage", str(st["recent"])), ("Zugriffe gesamt", str(st["hits"]))]
        if c["description"]:
            kv.append(("Beschreibung", esc(c["description"])))
        new_link = f'<a class="oaap-btn primary" href="/manage/new?campaign={esc(c["id"])}">Neuer Link in dieser Kampagne</a>' if not c["archived"] else ""
        body = ui.af.back("/manage/campaigns", "Zu den Kampagnen") + ui.notice_card(notice) + ui.errors_card(errors)
        body += (f'<div class="oaap-card">{("<p class=oaap-muted>" + crumbs + "</p>") if crumbs else ""}'
                 f'<div class="oaap-objhead"><h1>{esc(c["title"])}</h1>{" " + ui.af.badge("archiviert") if c["archived"] else ""}</div>'
                 '<dl class="oaap-kv">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in kv) + f"</dl><p>{new_link}</p></div>")
        inner = f"""<div class="ww-stats">
    <div><h3>Letzte 30 Tage</h3>{ui.day_table(st["by_day"])}</div>
    <div><h3>Aufrufe je Kanal</h3>{ui.bars(st["by_channel"], label_map=dict(store.CHANNELS, none="ohne Kanal"))}</div>
    <div><h3>Geräte</h3>{ui.bars(st["by_class"], label_map={"desktop": "Desktop", "mobile": "Mobil", "bot": "Automat/Vorschau", "unknown": "unbekannt"})}</div>
    <div><h3>Herkunft (Referer)</h3>{ui.bars({r["referer"]: r["n"] for r in st["top_referers"]})}</div></div>
  <p class="oaap-muted">Gezählt werden Aufrufe, bei denen der Link seinen Zweck erfüllt hat (weitergeleitet, geladen, heruntergeladen). Areas mit der Stufe „nur Zähler“ tragen nur zu den Zugriffen gesamt bei.</p>"""
        body += ui.af.card("Zahlen", inner)
        if st["by_child"]:
            rows = [f'<tr><td><a href="/manage/campaigns/{esc(k["id"])}">{esc(k["title"])}</a></td>'
                    f'<td class="oaap-num">{k["links"]}</td><td class="oaap-num">{k["recent"]}</td><td class="oaap-num">{k["hits"]}</td></tr>'
                    for k in st["by_child"]]
            body += ui.af.card("Unterkampagnen", ui.af.table(
                '<th>Kampagne</th><th class="oaap-num">Links</th><th class="oaap-num">Aufrufe 30 Tage</th><th class="oaap-num">Zugriffe gesamt</th>', rows))
        links = [l for l in store.campaign_links(DB, c["id"]) if areas.get(l["area"]) and who.may_see(l, areas[l["area"]])]
        hidden = st["links"] - len(links)
        lrows = [f'<tr><td><a href="/manage/links/{esc(l["id"])}"><code>{esc(l["area"])}/{esc(l["key"])}</code></a></td>'
                 f'<td>{esc(l["title"] or "")}</td>'
                 f'<td class="oaap-minor">{esc(camps[l["campaign_id"]]["title"]) if l["campaign_id"] in camps else ""}</td>'
                 f'<td class="oaap-minor">{esc(store.CHANNELS.get(l["channel"], ""))}</td>'
                 f'<td class="oaap-num">{st["by_link"].get(l["id"], 0)}</td><td class="oaap-num">{l["hit_count"]}</td></tr>'
                 for l in links]
        body += ui.af.card("Links", ui.af.table(
            '<th>Link</th><th>Titel</th><th class="oaap-minor">Kampagne</th><th class="oaap-minor">Kanal</th>'
            '<th class="oaap-num">Aufrufe 30 Tage</th><th class="oaap-num">Zugriffe gesamt</th>', lrows,
            empty_text="Noch keine eigenen Links in dieser Kampagne.")
            + (f'<p class="oaap-muted">Dazu {hidden} Links anderer Personen — sie zählen mit, Titel und Ziel sehen nur ihre Ersteller.</p>' if hidden > 0 else ""))
        if who.may_edit_campaign(c):
            arch = ("unarchive", "Wieder aktivieren") if c["archived"] else ("archive", "Archivieren")
            body += ui.af.card("Bearbeiten", self.campaign_form({}, c) + f"""
  <div class="ww-row" style="margin-top:1rem">
    <form method="post"><input type="hidden" name="_action" value="{arch[0]}"><button type="submit">{arch[1]}</button></form>
    <form method="post" onsubmit="return confirm('Diese Kampagne löschen? Das geht nur, solange sie leer ist.')"><input type="hidden" name="_action" value="delete"><button type="submit" class="danger">Löschen</button></form>
  </div>""")
        return ui.page(c["title"], body, who, VERSION, self.nav(who, "campaigns"),
                       obj=f"Kampagne:{c['key']}", obj_title=c["title"])

    @staticmethod
    def _ancestors(c, camps):
        out, cur, seen = [], c.get("parent_id"), set()
        while cur and cur in camps and cur not in seen:
            seen.add(cur)
            out.insert(0, cur)
            cur = camps[cur].get("parent_id")
        return out

    def campaign_action(self, who, c):
        form = self.read_form()
        if not who.may_edit_campaign(c):
            self.send_html(403, self.campaign_page(who, c, errors=["Ändern darf, wer die Kampagne angelegt hat, und die Verwaltung."]))
            return
        action = form.get("_action", "")
        back = f"/manage/campaigns/{c['id']}?ok="
        if action in ("archive", "unarchive"):
            store.update_campaign(DB, c["id"], {"archived": 1 if action == "archive" else 0})
            self.redirect(back + urllib.parse.quote("Archiviert." if action == "archive" else "Wieder aktiv."))
            return
        if action == "delete":
            refusal = store.delete_campaign(DB, c["id"])
            if refusal:
                self.send_html(409, self.campaign_page(who, c, errors=[refusal]))
                return
            self.redirect("/manage/campaigns?ok=" + urllib.parse.quote("Kampagne gelöscht."))
            return
        if action == "edit":
            fields, errors = store.validate_campaign(DB, form, existing=c)
            if errors:
                self.send_html(422, self.campaign_page(who, c, errors=errors))
                return
            store.update_campaign(DB, c["id"], fields)
            self.redirect(back + urllib.parse.quote("Gespeichert."))
            return
        self.send_html(400, self.campaign_page(who, c, errors=["Unbekannte Aktion."]))

    def area_report(self, areas, base_path, admin):
        counts = store.area_counts(DB)
        q = ui.af.Query(self.params(), filters=("typ", "aktiv"), default_sort="area")
        rows = [a for a in areas
                if (not q.filters["typ"] or a["type"] == q.filters["typ"])
                and (not q.filters["aktiv"] or bool(a["active"]) == (q.filters["aktiv"] == "ja"))]
        href = "/admin/areas/" if admin else "/manage/areas/"

        def row(a):
            c = counts.get(a["slug"], {})
            state = ui.af.badge("aktiv", "ok") if a["active"] else ui.af.badge("inaktiv")
            if not a["open_for_users"]:
                state += ' <span class="oaap-muted">nur Verantwortliche</span>'
            return (f'<tr><td><a href="{href}{esc(a["slug"])}"><code>{esc(a["slug"])}</code></a></td>'
                    f'<td>{esc(a["type_label"])}</td><td>{esc(a["title"])}</td>'
                    + (f'<td class="oaap-minor">{esc(", ".join(a["responsible"]))}</td>' if admin else "")
                    + f'<td>{state}</td>'
                    + (f'<td class="oaap-minor">{esc(store.LOG_LABELS[a["log_level"]])}, {a["log_retention_days"]} T</td>' if admin else "")
                    + f'<td class="oaap-num">{c.get("links", 0)}</td><td class="oaap-num">{c.get("hits", 0)}</td></tr>')
        cols = [("Area", "area", lambda a: a["slug"], ""),
                ("Typ", "typ", lambda a: a["type_label"], ""),
                ("Titel", "titel", lambda a: a["title"] or "", "")]
        if admin:
            cols.append(("Verantwortliche", "resp", lambda a: ", ".join(a["responsible"]), "oaap-minor"))
        cols.append(("Status", "status", lambda a: "0" if a["active"] else "1", ""))
        if admin:
            cols.append(("Speichern", "", None, "oaap-minor"))
        cols += [("Links", "links", lambda a: counts.get(a["slug"], {}).get("links", 0), "oaap-num"),
                 ("Zugriffe", "hits", lambda a: counts.get(a["slug"], {}).get("hits", 0), "oaap-num")]
        return ui.af.list_report(
            q, rows, cols, row, base=base_path + "?", noun="Areas",
            empty_text=("Noch keine Area. Ohne Area kann niemand einen Link anlegen. "
                        "<a href=\"/admin/new\">Neue Area</a> legt die erste an.") if admin else "Keine Area.",
            choices=[("typ", "Typ", [(t, store.TYPE_LABELS[t]) for t in store.TYPES]),
                     ("aktiv", "Aktiv", [("ja", "ja"), ("nein", "nein")])],
            placeholder="Slug, Titel …")

    def areas_page(self, who, base, slug):
        """Keyuser-Sicht: die verantworteten Areas, alle Links darin, Zahlen."""
        mine = [a for a in store.list_areas(DB) if who.manages(a)]
        if not mine:
            body = ui.af.pagehead("Areas") + ui.af.card(
                "Sie verantworten keine Area",
                '<p class="oaap-muted">Die Verwaltung trägt Verantwortliche je Area ein.</p>')
            return ui.page("Areas", body, who, VERSION, self.nav(who, "areas"))
        areas = {a["slug"]: a for a in store.list_areas(DB)}
        if slug and slug in areas and who.manages(areas[slug]):
            a = areas[slug]
            links = store.list_links(DB, area=slug)
            facts = ui.af.facts([
                ("Typ", esc(a["type_label"])),
                ("Erzeugte Keys", f'{a["key_length"]} Zeichen'),
                ("Wunsch-Keys", "ja" if a["custom_keys"] else "nein"),
                ("PIN", "Pflicht" if a["pin_required"] else "optional"),
                ("Vorgabe Lebensdauer", f'{a["default_ttl_days"] or "unbegrenzt"} Tage'),
                ("Höchstens für Benutzer", f'{a["max_ttl_days"] or "unbegrenzt"} Tage'),
                ("Speichertiefe", f'{esc(store.LOG_LABELS[a["log_level"]])}, {a["log_retention_days"]} Tage')])
            body = (ui.af.back("/manage/areas", "Zu den Areas")
                    + f'<div class="oaap-objhead"><h1>{esc(a["slug"])} — {esc(a["title"] or a["type_label"])}</h1>'
                    + (f'<p class="oaap-muted">{esc(a["description"])}</p>' if a["description"] else "")
                    + facts + "</div>"
                    + ui.af.card("Alle Links dieser Area",
                                 self.links_report(links, areas, f"/manage/areas/{slug}", show_owner=True,
                                                   empty_text="In dieser Area gibt es noch keine Links.")))
            body += self.stats_cards(store.stats(DB, area=slug), f"/api/v1/areas/{slug}/accesses?format=csv&limit=5000",
                                     store.accesses(DB, area=slug, limit=50), a)
            return ui.page(f"Area {slug}", body, who, VERSION, self.nav(who, "areas"),
                           obj=f"Area:{slug}", obj_title=a["title"] or slug)
        body = (ui.af.pagehead("Areas, die Sie verantworten")
                + self.area_report(mine, "/manage/areas", admin=False))
        return ui.page("Areas", body, who, VERSION, self.nav(who, "areas"))

    # =============================================================== admin

    def admin(self, method, parts):
        who = self.page_who()
        if who is None:
            return
        if not who.is_admin:
            self.drain()
            self.send_html(403, ui.page("Nur Verwaltung", '<div class="oaap-card"><h1>Nur für die Rolle admin</h1></div>', who, VERSION, self.nav(who, "admin")))
            return
        base = self.base_url()
        if not parts and method == "GET":
            self.send_html(200, self.admin_page(who, notice=self.query.get("ok", "")))
            return
        if parts == ["new"] and method == "GET":
            self.send_html(200, self.admin_new_page(who))
            return
        if parts == ["hosts"] and method == "POST":
            form = self.read_form()
            extra, errors = store.normalize_hosts(form.get("hosts", ""))
            default = form.get("default", "").strip().lower().rstrip("/")
            if default and default not in PLATFORM_HOSTS + extra:
                errors.append("Vorgabe: muss eine der Adressen sein")
            if errors:
                self.send_html(422, self.admin_page(who, errors=errors, hosts_text=form.get("hosts", "")))
                return
            store.set_hosts(DB, extra)
            store.set_setting(DB, "default_host", default)
            self.redirect("/admin?ok=" + urllib.parse.quote(
                "Adressen gespeichert." if PLATFORM_HOSTS or extra else "Keine Adressen eingetragen; es gilt die Adresse der Anfrage."))
            return
        if parts and parts[0] == "areas":
            if len(parts) == 1 and method == "POST":
                form = self.read_form()
                # Kästchen, die nicht angekreuzt sind, kommen im Formular nicht vor
                for name in ("open_for_users", "active", "custom_keys", "pin_required"):
                    form.setdefault(name, "0")
                fields, errors = store.validate_area(form, creating=True)
                if not errors and store.get_area(DB, fields["slug"]):
                    errors.append("slug: gibt es schon")
                if errors:
                    self.send_html(422, self.admin_new_page(who, errors=errors, data=form))
                    return
                area = store.create_area(DB, fields)
                self.redirect(f"/admin/areas/{area['slug']}?ok=" + urllib.parse.quote("Area angelegt."))
                return
            if len(parts) == 2:
                area = store.get_area(DB, parts[1])
                if area is None:
                    self.drain()
                    self.send_html(404, ui.page("Nicht gefunden", '<div class="oaap-card"><h1>Diese Area gibt es nicht</h1></div>', who, VERSION, self.nav(who, "admin")))
                    return
                if method == "GET":
                    self.send_html(200, self.admin_area_page(who, area, base, notice=self.query.get("ok", "")))
                    return
                if method == "POST":
                    form = self.read_form()
                    if form.get("_action") == "delete":
                        for link in store.list_links(DB, area=area["slug"], include_deleted=True):
                            store.remove_file(FILES_DIR, area["slug"], link["id"])
                        store.delete_area(DB, area["slug"])
                        self.redirect("/admin?ok=" + urllib.parse.quote(f"Area {area['slug']} gelöscht."))
                        return
                    # Kästchen, die nicht angekreuzt sind, kommen im Formular nicht vor
                    for name in ("open_for_users", "active", "custom_keys", "pin_required"):
                        form.setdefault(name, "0")
                    fields, errors = store.validate_area(form, creating=False)
                    if errors:
                        self.send_html(422, self.admin_area_page(who, area, base, errors=errors))
                        return
                    store.update_area(DB, area["slug"], fields)
                    self.redirect(f"/admin/areas/{area['slug']}?ok=" + urllib.parse.quote("Gespeichert."))
                    return
        self.drain()
        self.send_html(404, ui.page("Nicht gefunden", '<div class="oaap-card"><h1>Hier ist nichts</h1></div>', who, VERSION, self.nav(who, "admin")))

    def area_form(self, a, creating):
        """Ein Formular für beide Fälle. `a` ist die Area oder ein dict mit Eingaben."""
        g = lambda k, d="": esc(str(a.get(k, d) if a.get(k) is not None else d))
        chk = lambda k, d: "checked" if (a.get(k, d) if k in a else d) in (True, 1, "1", "on") else ""
        types = "".join(f'<option value="{t}" {"selected" if a.get("type") == t else ""}>{esc(store.TYPE_LABELS[t])}</option>' for t in store.TYPES)
        levels = "".join(f'<option value="{l}" {"selected" if a.get("log_level", "standard") == l else ""}>{l} — {esc(store.LOG_LABELS[l])}</option>' for l in store.LOG_LEVELS)
        head = (f'<div><label>Slug (Pfadsegment)</label><input type="text" name="slug" maxlength="16" required value="{g("slug")}"></div>'
                f'<div><label>Typ</label><select name="type">{types}</select></div>') if creating else \
               f'<div><label>Slug</label><input type="text" value="{g("slug")}" disabled></div><div><label>Typ</label><input type="text" value="{esc(store.TYPE_LABELS.get(a.get("type", ""), ""))}" disabled></div>'
        resp = a.get("responsible", [])
        resp = ", ".join(resp) if isinstance(resp, list) else str(resp)
        return f"""{head}
    <div class="wide"><label>Titel</label><input type="text" name="title" maxlength="200" value="{g("title")}"></div>
    <div class="wide"><label>Beschreibung</label><input type="text" name="description" maxlength="2000" value="{g("description")}"></div>
    <div class="wide"><label>Verantwortliche (Benutzernamen, mit Komma; brauchen die Rolle keyuser)</label><input type="text" name="responsible" value="{esc(resp)}"></div>
    <div><label class="check"><input type="checkbox" name="active" value="1" {chk("active", 1)}> Area aktiv</label></div>
    <div><label class="check"><input type="checkbox" name="open_for_users" value="1" {chk("open_for_users", 1)}> Benutzer dürfen Links anlegen</label></div>
    <div><label class="check"><input type="checkbox" name="custom_keys" value="1" {chk("custom_keys", 1)}> Wunsch-Keys (für Verantwortliche)</label></div>
    <div><label class="check"><input type="checkbox" name="pin_required" value="1" {chk("pin_required", 0)}> PIN ist Pflicht</label></div>
    <div><label>Länge erzeugter Keys (4–8)</label><input type="number" name="key_length" min="4" max="8" value="{g("key_length", 6)}"></div>
    <div><label>PIN-Mindestlänge</label><input type="number" name="pin_min_length" min="3" max="12" value="{g("pin_min_length", 4)}"></div>
    <div><label>Vorgabe Lebensdauer in Tagen (0 = unbegrenzt)</label><input type="number" name="default_ttl_days" min="0" value="{g("default_ttl_days", 0)}"></div>
    <div><label>Höchstens Tage für Benutzer (0 = unbegrenzt)</label><input type="number" name="max_ttl_days" min="0" value="{g("max_ttl_days", 0)}"></div>
    <div><label>Höchstgröße je Datei in MB (Instanz erlaubt {MAX_UPLOAD_MB})</label><input type="number" name="max_file_mb" min="1" value="{g("max_file_mb", 100)}"></div>
    <div><label>Erlaubte Endungen (leer = alle)</label><input type="text" name="allowed_extensions" placeholder="pdf, zip" value="{g("allowed_extensions")}"></div>
    <div class="wide"><label>Speichertiefe der Zugriffe</label><select name="log_level">{levels}</select></div>
    <div><label>Aufbewahrung der Zugriffe in Tagen</label><input type="number" name="log_retention_days" min="1" value="{g("log_retention_days", 90)}"></div>"""

    def admin_new_page(self, who, errors=(), data=None):
        """Die Dialogseite „Neue Area“."""
        body = (ui.af.back("/admin", "Zur Verwaltung") + ui.af.pagehead("Neue Area")
                + ui.errors_card(errors)
                + ui.af.card("", f"""<p class="oaap-muted">Der Typ steht danach fest. Der Slug ist das erste Pfadsegment der öffentlichen Adresse; reserviert sind {esc(", ".join(sorted(store.RESERVED_SLUGS)))}.</p>
  <form class="ww-grid" method="post" action="/admin/areas">{self.area_form(data or {}, creating=True)}<div><button type="submit" class="primary">Anlegen</button></div></form>"""))
        return ui.page("Neue Area", body, who, VERSION, self.nav(who, "admin"))

    def admin_page(self, who, errors=(), data=None, notice="", hosts_text=None):
        body = (ui.af.pagehead("Verwaltung", '<a class="oaap-btn primary" href="/admin/new">Neue Area</a>')
                + ui.notice_card(notice) + ui.errors_card(errors))
        body += ui.af.card("Areas", self.area_report(store.list_areas(DB), "/admin", admin=True))
        if hosts_text is None:
            hosts_text = chr(10).join(store.get_hosts(DB))
        current = store.get_setting(DB, "default_host", "")
        platform_list = ("<ul class=\"ww-hostlist\">" + "".join(f"<li><code>{esc(h)}</code></li>" for h in PLATFORM_HOSTS) + "</ul>"
                         if PLATFORM_HOSTS else
                         "<p class=\"oaap-muted\">Die Plattform hat dieser Instanz keine Namen mitgegeben.</p>")
        choices = all_hosts()
        options = '<option value="">erste der Liste</option>' + "".join(
            f'<option value="{esc(h)}"{" selected" if h == current else ""}>{esc(h)}</option>' for h in choices)
        body += ui.af.card("Öffentliche Adressen", f"""<p class="oaap-muted">Die Namen, unter denen diese Instanz erreichbar ist. Die Plattform gibt sie der App mit (Hauptname, weitere Namen, Adresse des Servers); sie stehen hier zum Lesen.
  Darunter kann die Verwaltung Adressen ergänzen, eine je Zeile, ohne Schema gilt https. Die Vorgabe steht in Link-Adressen und QR-Codes, jede andere ist auf der Link-Seite wählbar.
  Gibt es gar keine Adresse, gilt die der Anfrage (<code>{esc(self.base_url())}</code>).</p>
  <h3>Von der Plattform</h3>{platform_list}
  <form method="post" action="/admin/hosts" class="oaap-form">
  <label>Ergänzte Adressen<textarea name="hosts" rows="3" placeholder="go.example.org">{esc(hosts_text)}</textarea></label>
  <label>Vorgabe<select name="default">{options}</select></label>
  <div><button type="submit" class="primary">Speichern</button></div></form>""")
        body += ui.af.card("REST-API", f"""<p class="oaap-muted">Basis <code>{esc(self.base_url())}/api/v1</code>, Anmeldung über die Sitzung oder einen API-Schlüssel der Plattform (<code>Authorization: Bearer oaapk_…</code>).
  Endpunkte: <code>me</code>, <code>hosts</code>, <code>areas</code>, <code>areas/&lt;slug&gt;/stats|accesses</code>, <code>links?area=</code>, <code>links/&lt;id&gt;</code>, <code>links/&lt;id&gt;/file|qr|stats|accesses</code>.
  Rollen wie in der Oberfläche. Einzelheiten in der Hilfe.</p>""")
        return ui.page("Verwaltung", body, who, VERSION, self.nav(who, "admin"))

    def admin_area_page(self, who, area, base, errors=(), notice=""):
        counts = store.area_counts(DB).get(area["slug"], {})
        body = (ui.af.back("/admin", "Zur Verwaltung") + ui.notice_card(notice) + ui.errors_card(errors)
                + f'<div class="oaap-objhead"><h1>Area {esc(area["slug"])}</h1>'
                + ui.af.facts([("Typ", esc(area["type_label"])), ("Links", str(counts.get("links", 0))),
                               ("Zugriffe", str(counts.get("hits", 0))),
                               ("Öffentlich unter", f'<code>{esc(base)}/{esc(area["slug"])}/&lt;key&gt;</code>')])
                + "</div>")
        body += ui.af.card("Eigenschaften", f"""<form class="ww-grid" method="post">{self.area_form(area, creating=False)}<div><button type="submit" class="primary">Speichern</button></div></form>""")
        body += ui.af.card("Löschen", f"""<p class="oaap-muted">Nimmt alle Links, Dateien und Zugriffszeilen dieser Area mit. Das ist endgültig.</p>
  <form method="post" onsubmit="return confirm('Area {esc(area["slug"])} mit allen Links löschen?')"><input type="hidden" name="_action" value="delete"><button type="submit" class="danger">Area löschen</button></form>""", "oaap-danger")
        body += self.stats_cards(store.stats(DB, area=area["slug"]), f"/api/v1/areas/{area['slug']}/accesses?format=csv&limit=5000",
                                 store.accesses(DB, area=area["slug"], limit=30), area)
        return ui.page(f"Area {area['slug']}", body, who, VERSION, self.nav(who, "admin"),
                       obj=f"Area:{area['slug']}", obj_title=area["title"] or area["slug"])


# ---------------------------------------------------------------- MCP
# Nur lesen, mit denselben Regeln wie /manage und die API: eigene Links
# sieht jede Person, alle Links einer Area nur, wer sie verantwortet (oder
# admin). Nie eine PIN, nie der Hash, nie eine Datei.

DOOR = mcpdoor.Door(
    "oaap-wegweiser", VERSION,
    "Kurzlinks, Zählpixel und Übergaben des Wegweisers suchen und lesen -- mit den Rechten "
    "der fragenden Person: eigene Links, und alle Links der Areas, die sie verantwortet.")


def mcp_who(who):
    return Who({"X-OAAP-User": who.get("user") or "", "X-OAAP-User-Id": who.get("user_id") or "",
                "X-OAAP-Display-Name": who.get("display_name") or "",
                "X-OAAP-Roles": ",".join(who.get("roles") or [])})


def _mcp_person(who):
    w = mcp_who(who)
    if not w.known:
        raise mcpdoor.Refused("Ohne angemeldete Person gibt es hier nichts.")
    return w


def _mcp_link(link, area, base):
    ts = store.now_iso()
    key, word, _kind = ui.link_status(link, ts)
    out = {"id": link["id"], "area": link["area"], "key": link["key"],
           "url": f"{base}/{link['area']}/{link['key']}" if base else f"/{link['area']}/{link['key']}",
           "type": area["type"] if area else "", "title": link["title"] or "",
           "status": key, "status_text": word, "hits": link["hit_count"],
           "last_hit_at": link["last_hit_at"], "created_at": link["created_at"],
           "created_by": link["created_by_name"], "expires_at": link["expires_at"],
           "pin": bool(link["has_pin"])}
    if area and area["type"] == "redirect":
        out["target_url"] = link["target_url"] or ""
        out["valid_from"] = link.get("valid_from")
        out["fallback_url"] = link.get("fallback_url") or ""
    if link.get("ref"):
        out["ref"] = link["ref"]
    if area and area["type"] in ("download_once", "download_window", "upload_once"):
        out["file_name"] = link["file_name"] or ""
        out["downloads"] = link["download_count"]
    return out


def _mcp_base():
    hosts = all_hosts(store.get_setting(DB, "default_host", ""))
    return hosts[0] if hosts else ""


def _visible_links(w, area_slug=""):
    areas = {a["slug"]: a for a in store.list_areas(DB)}
    if area_slug:
        a = areas.get(area_slug)
        if a is None:
            raise mcpdoor.Refused("Diese Area gibt es nicht.")
        links = store.list_links(DB, area=area_slug) if w.manages(a) else store.list_links(DB, w.id, area_slug)
    else:
        own = store.list_links(DB, w.id)
        managed = [l for s, a in areas.items() if w.manages(a) for l in store.list_links(DB, area=s)]
        seen, links = set(), []
        for l in own + managed:
            if l["id"] not in seen:
                seen.add(l["id"])
                links.append(l)
    return links, areas


@DOOR.tool("wegweiser_search", "Links suchen",
           "Sucht Kurzlinks, Zählpixel und Übergaben nach Wort (Key, Titel, Ziel), Area und Status. "
           "Liefert eigene Links und die der Areas, die die Person verantwortet.",
           {"q": {"type": "string", "description": "Suchwort"},
            "area": {"type": "string", "description": "Slug der Area"},
            "status": {"type": "string", "description": "active, expired, disabled, used, waiting oder received"}})
def _mcp_search(args, who):
    w = _mcp_person(who)
    links, areas = _visible_links(w, str(args.get("area") or "").strip())
    q = ui.af.Query({"q": str(args.get("q") or "")})
    want = str(args.get("status") or "").strip()
    ts = store.now_iso()
    hits = [l for l in links if q.matches(l["area"], l["key"], l["title"], l.get("target_url"), l["note"])
            and (not want or ui.link_status(l, ts)[0] == want)]
    base = _mcp_base()
    return {"links": [_mcp_link(l, areas.get(l["area"]), base) for l in hits[:100]], "total": len(hits)}


@DOOR.tool("wegweiser_link_read", "Einen Link lesen",
           "Liest einen Link (Kennung oder area/key) mit Status, Ziel, Datei, Zugriffen und der "
           "Verteilung der Ergebnisse der letzten 30 Tage.",
           {"link": {"type": "string", "description": "Kennung des Links oder area/key"}},
           required=("link",))
def _mcp_read(args, who):
    w = _mcp_person(who)
    ref = str(args.get("link") or "").strip().strip("/")
    link = store.get_link(DB, ref)
    if link is None and "/" in ref:
        slug, key = ref.split("/", 1)
        link = store.find_link(DB, slug, key) if store.valid_key(key) else None
    area = store.get_area(DB, link["area"]) if link and not link["deleted_at"] else None
    if link is None or area is None or not w.may_see(link, area):
        raise mcpdoor.Refused("Diesen Link gibt es nicht oder Sie sehen ihn nicht.")
    st = store.stats(DB, link_id=link["id"], days=30)
    return {**_mcp_link(link, area, _mcp_base()), "note": link["note"] or "",
            "results_30d": st.get("by_result") or {}}


@DOOR.tool("wegweiser_areas", "Areas",
           "Listet die Areas, in denen die Person Links anlegen darf oder die sie verantwortet, mit "
           "Typ, Titel und Regeln (PIN, Lebensdauer).")
def _mcp_areas(args, who):
    w = _mcp_person(who)
    counts = store.area_counts(DB)
    return {"areas": [{"slug": a["slug"], "type": a["type"], "type_text": a["type_label"],
                       "title": a["title"], "manager": w.manages(a), "may_create": w.may_use(a),
                       "pin_required": bool(a["pin_required"]), "max_ttl_days": a["max_ttl_days"],
                       **({"links": counts.get(a["slug"], {}).get("links", 0)} if w.manages(a) else {})}
                      for a in store.list_areas(DB) if w.may_use(a) or w.manages(a)]}


@DOOR.tool("wegweiser_campaigns", "Kampagnen",
           "Listet die Kampagnen des Wegweisers als Baum (Pfad, Kurzname, Zeitraum) mit Links und "
           "Aufrufen über alle Ebenen darunter; mit `campaign` die Zahlen einer Kampagne: Aufrufe je "
           "Tag, je Kanal und je Unterkampagne. Nur Zählungen, keine Personen.",
           {"campaign": {"type": "string", "description": "Kennung oder Kurzname einer Kampagne"},
            "days": {"type": "integer", "description": "Zeitraum in Tagen (Vorgabe 30)"}})
def _mcp_campaigns(args, who):
    _mcp_person(who)
    try:
        days = max(1, min(366, int(args.get("days") or 30)))
    except (TypeError, ValueError):
        days = 30
    ref = str(args.get("campaign") or "").strip()
    if ref:
        c = store.get_campaign(DB, ref)
        if c is None:
            raise mcpdoor.Refused("Diese Kampagne gibt es nicht.")
        st = store.campaign_stats(DB, c["id"], days=days)
        return {"campaign": {"key": c["key"], "title": c["title"], "path": c["path"],
                             "starts_on": c["starts_on"], "ends_on": c["ends_on"], "archived": c["archived"]},
                "days": days, "links": st["links"], "calls": st["recent"], "hits_total": st["hits"],
                "by_day": st["by_day"], "by_channel": st["by_channel"],
                "by_child": [{"key": k["key"], "title": k["title"], "links": k["links"], "calls": k["recent"]}
                             for k in st["by_child"]]}
    camps = store.list_campaigns(DB)
    totals = store.rollup(camps, store.campaign_counts(DB, days))
    return {"days": days, "campaigns": [
        {"key": c["key"], "title": c["title"], "path": c["path"], "depth": c["depth"],
         "starts_on": c["starts_on"], "ends_on": c["ends_on"], "archived": c["archived"],
         "links": totals[c["id"]]["links"], "calls": totals[c["id"]]["recent"]} for c in camps]}


DOOR.prompt("wegweiser_find", "Link finden",
            "Findet einen Kurzlink und nennt Adresse und Status.",
            "Suche mit wegweiser_search nach „{was}“ und nenne für jeden Treffer die Adresse, "
            "den Titel und ob er noch gilt.", arguments=("was",))
DOOR.prompt("wegweiser_report", "Wie läuft ein Link?",
            "Fasst die Zugriffe auf einen Link zusammen.",
            "Lies mit wegweiser_link_read den Link „{link}“ und fasse in wenigen Sätzen zusammen: "
            "Status, Zugriffe insgesamt und die Ergebnisse der letzten 30 Tage.", arguments=("link",))


# ---------------------------------------------------------------- Aufräumen

def sweeper(interval=3600):
    while True:
        time.sleep(interval)
        try:
            store.sweep(DB, FILES_DIR, log)
        except Exception as e:  # der Lauf darf den Dienst nie mitreißen
            log(f"sweep fehlgeschlagen: {e}")


def cli(argv):
    if argv[:1] == ["sweep"]:
        store.sweep(DB, FILES_DIR, log)
        return 0
    print("Aufrufe: sweep")
    return 2


def main():
    if len(sys.argv) > 1:
        sys.exit(cli(sys.argv[1:]))
    store.sweep(DB, FILES_DIR, log)
    threading.Thread(target=sweeper, daemon=True).start()
    log(f"Wegweiser {VERSION} auf Port {PORT} — Daten unter {DATA_DIR}, "
        f"höchstens {MAX_UPLOAD_MB} MB je Datei, Zeitzone {TZ}")
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
