"""Webbaukasten (I-84, Prototyp nach dem Vorbild des Odoo-Website-Builders).

Zwei Türen in einer App:
  /       öffentlich: die zuletzt veröffentlichte Seite als fertiges HTML aus /data/public
  /edit   nur admin: der Editor -- die echte Seite in einem Rahmen, Texte direkt auf der
          Seite bearbeiten, Bausteine hineinziehen, Design einmal für alles, Ampel je Seite,
          ein Knopf „Veröffentlichen“.

Der Entwurf liegt in /data/site.json, Bilder in /data/media (der Browser verkleinert sie
vor dem Hochladen auf 1600 und 800 Pixel). Veröffentlichen schreibt alle Seiten, die
benutzten Bilder und die Sitemap in einen neuen Ordner und tauscht ihn in einem Zug aus.
Seit 0.3.0 das Kontaktformular: /_form/send nimmt an, was ein Besucher schickt, und
legt daraus einen Vorgang im Mandanten an (webbau/forms.py, runtime 2.24). Seit 0.4.0
Rückgängig/Wiederholen für jede Änderung am Entwurf (webbau/undo.py) und frühere
Fassungen, die man in den Entwurf zurückholt. Seit 0.5.0 der Schnellstart: Thema,
Stil, Name -- eine fertige Seite mit Beispieltexten (webbau/templates.py), dazu
Stile für das ganze Design und acht weitere Bausteine mit Ansichten. Seit 0.6.0 die
Sichtbarkeit: Suchmaschinen ja/nein, KI-Dienste ja/nur für Antworten/nein (robots.txt,
/llms.txt), ein Bild für geteilte Links, Bestätigungscodes und IndexNow (webbau/indexnow.py).
Seit 0.9.0 Feeds zum Abonnieren: /feed.xml (Neuigkeiten, RSS) und /termine.ics
(Termine für den Kalender), beide beim Veröffentlichen geschrieben (webbau/feeds.py).
Seit 0.10.0 zwei weitere Betriebsarten (RFC-0151, WEBBAU_MODE): `office` -- die Redaktion
bearbeitet und schickt Fassungen an eine Test- und eine Produktiv-Ausgabe (webbau/office.py);
`outlet` -- die Ausgabe nimmt sie über /_ausgabe/v1 an und liefert aus (webbau/outlet.py).
Ohne Einstellung bleibt alles wie bisher (`single`).
Seit 0.11.0 das Prozessformular (RFC-0152 Stufe 3): ein Baustein, der das öffentliche
Startformular eines Prozesses der App „Vorgänge“ zeigt; /_form/prozess startet den Prozess.

Nur Standardbibliothek plus appframe/ (Kopie aus lib/).
"""
import base64
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

import appframe as af
from webbau import feeds, forms, indexnow, model, office, outlet, render, templates, undo

APP_NAME = "Webbaukasten"
APP_ID = "webbau"
VERSION = "0.12.0"
PORT = int(os.environ.get("PORT", "8000"))
DATA = os.environ.get("WEBBAU_DATA_DIR", "/data")
HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
BODY_LIMIT = 12 * 1024 * 1024
IMG_MAX = 4 * 1024 * 1024
ADMIN_ROLES = {"admin", "tenant_admin", "server_admin"}
LOCK = threading.Lock()
FORM_BODY_LIMIT = 32 * 1024
MODE = (os.environ.get("WEBBAU_MODE") or "single").strip().lower()
if MODE not in ("single", "office", "outlet"):
    print(f"WEBBAU_MODE={MODE!r} unbekannt – ich arbeite als single.", flush=True)
    MODE = "single"
# Die Kopfzeile der veröffentlichten Seiten: sie haben nie ein Skript (RFC-0151 D10).
PUBLIC_CSP = "script-src 'none'; object-src 'none'; base-uri 'none'"
esc = af.esc


# ------------------------------------------------------------------ Ablage
def p(*parts):
    return os.path.join(DATA, *parts)


def write_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    os.replace(tmp, path)


def load_site():
    try:
        with open(p("site.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        # Eine Ausgabe, die sich gelöst hat (RFC-0151 §3): die zuletzt angenommene Fassung
        # wird der Entwurf. Sonst eine leere Seite.
        s = load_published() if MODE != "outlet" else None
        if s:
            s = dict(s, rev=1)
            s.pop("published", None)
        else:
            s = model.empty_site(os.environ.get("WEBBAU_SITE_NAME") or "Unser Verein")
        save_site(s)
        return s


def save_site(s):
    os.makedirs(DATA, exist_ok=True)
    write_atomic(p("site.json"), json.dumps(s, ensure_ascii=False, indent=1))


OP_LABEL = {"set_field": "Text geändert", "add_block": "Baustein eingefügt", "move_block": "Baustein verschoben",
            "delete_block": "Baustein entfernt", "duplicate_block": "Baustein verdoppelt",
            "add_item": "Eintrag hinzugefügt", "delete_item": "Eintrag entfernt", "move_item": "Eintrag verschoben",
            "put_item": "Eintrag geändert", "set_page": "Seite geändert", "add_page": "Seite angelegt",
            "delete_page": "Seite gelöscht", "move_page": "Seite verschoben", "set_design": "Design geändert"}
OP_LABEL["set_visibility"] = "Sichtbarkeit geändert"
FIELD_LABEL = {"variant": "Ansicht geändert", "bg": "Hintergrund geändert"}


def commit(new, key=None, label=""):
    """Eine Änderung am Entwurf speichern und für Rückgängig merken (unter LOCK)."""
    UNDO.record(load_site(), new, key, label)
    save_site(new)


def op_key(op):
    """Tippen in demselben Feld ist ein Schritt."""
    if op.get("op") == "set_field":
        return f"f|{op.get('page')}|{op.get('block')}|{op.get('path')}"
    if op.get("op") in ("set_page", "set_design", "set_visibility"):
        return f"{op['op']}|{op.get('page')}|" + ",".join(sorted(k for k in op if k not in ("op", "page", "rev")))
    return None


# --------------------------------------------------------------- Fassungen
VERSION_RE = re.compile(r"^\d{8}-\d{6}(?:-\d{1,3})?$")


def hkey(name):
    """Reihenfolge der Fassungen: Zeit, dann laufende Nummer (…-2 nach …)."""
    stem = name[:-5] if name.endswith(".json") else name
    return stem[:15], int(stem[16:] or 1) if stem[16:].isdigit() else 1


def versions():
    """Die veröffentlichten Fassungen, neueste zuerst: [{id, at, by, pages}]."""
    out = []
    try:
        names = sorted((n for n in os.listdir(p("history")) if n.endswith(".json")), key=hkey, reverse=True)
    except OSError:
        return out
    for n in names:
        vid = n[:-5]
        if not VERSION_RE.match(vid):
            continue
        try:
            with open(p("history", n), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        v = d.get("_version") or {}
        at = v.get("at") or f"{vid[:4]}-{vid[4:6]}-{vid[6:8]}T{vid[9:11]}:{vid[11:13]}:{vid[13:15]}Z"
        out.append({"id": vid, "at": at, "by": v.get("by") or "", "pages": [pg["title"] for pg in d.get("pages") or []]})
    if out:
        out[0]["live"] = True
    return out


def restore(vid, by):
    """Eine Fassung in den Entwurf holen -- veröffentlicht wird erst auf Knopfdruck."""
    if not VERSION_RE.match(str(vid or "")):
        raise model.OpError("Diese Fassung gibt es nicht.")
    try:
        with open(p("history", vid + ".json"), encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        raise model.OpError("Diese Fassung gibt es nicht (mehr).")
    cur = load_site()
    new = undo.with_content(cur, old)
    commit(new, None, "Fassung vom " + vid[6:8] + "." + vid[4:6] + ". zurückgeholt")
    return new


# ------------------------------------------------------------- Schnellstart
def fresh(s):
    """Unberührt: nie veröffentlicht und seit dem Anlegen nicht geändert."""
    return not s.get("published") and int(s.get("rev") or 0) <= 1


def from_template(body):
    logo = body.get("logo")
    if logo and not isinstance(logo, dict):
        raise model.OpError("Bild erwartet.")
    if logo and not os.path.exists(p("media", str(logo.get("src") or "x/"))):
        raise model.OpError("Das Logo ist nicht (mehr) da – bitte noch einmal hochladen.")
    return templates.build(body.get("theme"), body.get("style"), body.get("name"), body.get("place") or "",
                           body.get("primary") or None, body.get("accent") or None, logo)


def start(body):
    """Eine Vorlage in den Entwurf holen (unter LOCK) -- Rückgängig holt den alten zurück."""
    tpl = from_template(body)
    tpl.pop("visibility", None)              # eine neue Vorlage schaltet die Sichtbarkeit nicht um
    new = undo.with_content(load_site(), tpl)
    label = "Vorlage „" + templates.THEMES[body["theme"]]["label"] + "“ übernommen"
    commit(new, None, label)
    return new


def template_preview(q):
    """Die Startseite einer Vorlage als fertiges HTML für die Vorschau im Assistenten."""
    one = lambda k: (q.get(k) or [""])[0]          # noqa: E731
    logo = None
    if model.IMG_RE.match(one("logo")):
        try:
            logo = {"src": one("logo"), "src_small": one("logo"), "w": int(one("lw")), "h": int(one("lh"))}
        except ValueError:
            logo = None
    s = templates.build(one("theme"), one("style"), one("name") or "Ihr Name", one("place"),
                        one("primary") or None, one("accent") or None, logo)
    ctx = render.Ctx(edit=False, base="#", media="/edit/media/", site_url="")
    return render.render_page(s, s["pages"][0], ctx, noindex=True)


def load_published():
    """Die zuletzt veröffentlichte Fassung (für das Formular), None vor dem ersten Mal."""
    try:
        with open(p("published.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def site_url():
    """Die öffentliche Adresse: WEBBAU_SITE_URL, sonst der erste Name der Instanz
    (OAAP_INSTANCE_NAMES nennt immer https, runtime 2.8.1). In der Redaktion die Adresse,
    die die Produktiv-Ausgabe (sonst die Test-Ausgabe) zuletzt selbst genannt hat."""
    if MODE == "office":
        live = OFFICE.load()["live"]
        return ((live.get("production") or live.get("test") or {}).get("url") or "").rstrip("/")
    u = (os.environ.get("WEBBAU_SITE_URL") or "").strip()
    if u:
        return u.rstrip("/")
    for n in re.split(r"[\s,]+", os.environ.get("OAAP_INSTANCE_NAMES") or ""):
        if n.startswith(("https://", "http://")):
            return n.rstrip("/")
    return ""


def who(headers):
    roles = {r.strip() for r in (headers.get("X-OAAP-Roles") or "").split(",") if r.strip()}
    return {"user": (headers.get("X-OAAP-User") or "").strip(),
            "name": unquote(headers.get("X-OAAP-Display-Name") or "") or (headers.get("X-OAAP-User") or ""),
            "admin": bool(roles & ADMIN_ROLES)}


# ------------------------------------------------------------------- Bilder
def sniff(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def store_image(body):
    """{large, small: base64, w, h} → das Bildobjekt des Modells. Nur JPEG, PNG,
    WebP (am Inhalt erkannt, nie SVG); Name = Prüfsumme, gleiche Bilder einmal."""
    try:
        large = base64.b64decode(body.get("large") or "", validate=True)
        small = base64.b64decode(body.get("small") or "", validate=True) if body.get("small") else b""
        w, h = int(body.get("w")), int(body.get("h"))
    except (ValueError, TypeError):
        raise model.OpError("Das Bild kam nicht vollständig an.")
    if not large or len(large) > IMG_MAX or len(small) > IMG_MAX:
        raise model.OpError("Bild zu groß (höchstens 4 MB nach dem Verkleinern).")
    ext = sniff(large)
    if not ext or (small and sniff(small) != ext):
        raise model.OpError("Nur JPEG, PNG oder WebP.")
    key = hashlib.sha256(large).hexdigest()[:16]
    os.makedirs(p("media"), exist_ok=True)
    name = f"{key}.{ext}"
    if not os.path.exists(p("media", name)):
        write_atomic(p("media", name), large)
    small_name = name
    if small:
        small_name = f"{key}-s.{ext}"
        if not os.path.exists(p("media", small_name)):
            write_atomic(p("media", small_name), small)
    return model.clean_image({"src": name, "src_small": small_name, "w": w, "h": h, "alt": ""})


# ------------------------------------------------------------ Veröffentlichen
def test_view(s):
    """Die Fassung für eine Test-Ausgabe (RFC-0151 §7): nie in Suchmaschinen, kein IndexNow."""
    v = dict(model.vis(s), search=False, indexnow=False)
    return dict(s, visibility=v)


def render_into(s, folder, url, test=False):
    """Alle Dateien einer Veröffentlichung in `folder` (wird neu angelegt). Gibt die
    Sichtbarkeit zurück, nach der geschrieben wurde."""
    if test:
        s = test_view(s)
    ctx = render.Ctx(edit=False, base="/", media="/img/", site_url=url)
    ctx.test = test
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(os.path.join(folder, "img"))
    for page in s["pages"]:
        d = os.path.join(folder, page["slug"]) if page["slug"] else folder
        os.makedirs(d, exist_ok=True)
        write_atomic(os.path.join(d, "index.html"), render.render_page(s, page, ctx))
    for name in model.images_in(s):
        src = p("media", name)
        if os.path.exists(src):
            shutil.copyfile(src, os.path.join(folder, "img", name))
    v = model.vis(s)
    sm = render.sitemap(s, url) if v["search"] else ""
    if sm:
        write_atomic(os.path.join(folder, "sitemap.xml"), sm)
    write_atomic(os.path.join(folder, "robots.txt"), render.robots_txt(s, url))
    llms = render.llms_txt(s, url)
    if llms:
        write_atomic(os.path.join(folder, "llms.txt"), llms)
    for name, body in (("feed.xml", feeds.rss(s, url)), ("termine.ics", feeds.ics(s, url))):
        if body:
            write_atomic(os.path.join(folder, name), body)
    if v["indexnow"] and v["search"] and v["indexnow_key"]:
        write_atomic(os.path.join(folder, v["indexnow_key"] + ".txt"), v["indexnow_key"])
    return v


def record_version(s, by):
    """Eine Fassung in history/ ablegen (die letzten 20, live gehaltene bleiben). -> (id, at)"""
    os.makedirs(p("history"), exist_ok=True)
    now = time.gmtime()
    stamp = base = time.strftime("%Y%m%d-%H%M%S", now)
    n = 1
    while os.path.exists(p("history", f"{stamp}.json")):     # zwei in derselben Sekunde
        n += 1
        stamp = f"{base}-{n}"
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", now)
    write_atomic(p("history", f"{stamp}.json"), json.dumps(dict(s, _version={"at": at, "by": by}),
                                                          ensure_ascii=False))
    keep = OFFICE.live_versions() if MODE == "office" else set()
    for old_v in sorted(os.listdir(p("history")), key=hkey)[:-20]:     # die letzten 20 Fassungen
        if old_v[:-5] not in keep:
            os.remove(p("history", old_v))
    return stamp, at


def publish(s, by):
    """„Veröffentlichen“: hier (single), an die erste Ausgabe (office), nie in einer Ausgabe."""
    if MODE != "outlet" and any(b["type"] == "process" for pg in s["pages"] for b in pg["blocks"]):
        # 0.11.0 (RFC-0152 D9): die Feldlisten der Prozessformulare jetzt holen und einfrieren
        s = forms.freeze_forms(s, CASES.info(max_age=0))
    if MODE == "office":
        return office_publish(s, by)
    if MODE == "outlet":
        raise model.OpError("Diese Instanz ist eine Ausgabe – veröffentlicht wird in der Redaktion.")
    return publish_here(s, by)


def publish_here(s, by):
    url = site_url()
    new = p("public.new")
    v = render_into(s, new, url)
    ping = []
    if v["indexnow"] and v["search"] and v["indexnow_key"]:
        ping = changed_urls(s, url, new, p("public"), v["indexnow_key"])
    old = p("public.old")
    shutil.rmtree(old, ignore_errors=True)
    if os.path.isdir(p("public")):
        os.rename(p("public"), old)
    os.rename(new, p("public"))
    shutil.rmtree(old, ignore_errors=True)
    stamp, at = record_version(s, by)
    write_atomic(p("published.json"), json.dumps(s, ensure_ascii=False))
    s = dict(s, published={"rev": s["rev"], "at": at, "by": by})
    save_site(s)
    PINGER.later(url, v["indexnow_key"], ping)
    return s


# ------------------------------------------------------- Redaktion (RFC-0151)
def ship(model_s, role, stamp, by):
    """Eine Fassung für eine Ausgabe rendern und hinschicken. Die Ausgabe nennt ihre Adresse
    selbst (§4); die Redaktion rät sie nie."""
    st = OFFICE.status(role)
    if st.get("mode") != "outlet":
        raise model.OpError(f"Das Ziel {office.ROLE_LABEL[role]} ist keine Ausgabe (Betriebsart "
                            f"{st.get('mode') or 'unbekannt'}).")
    url = (st.get("site_url") or "").rstrip("/")
    folder = p("ship.new")
    v = render_into(model_s, folder, url, test=(role == "test"))
    write_atomic(os.path.join(folder, "published.json"), json.dumps(model_s, ensure_ascii=False))
    res = OFFICE.ship(role, folder, stamp, office_name())
    os.remove(os.path.join(folder, "published.json"))
    last = p("shipped", role)
    ping = []
    if role == "production" and v["indexnow"] and v["search"] and v["indexnow_key"] and url:
        ping = changed_urls(model_s, url, folder, last, v["indexnow_key"])
    os.makedirs(p("shipped"), exist_ok=True)
    shutil.rmtree(last, ignore_errors=True)
    os.rename(folder, last)
    OFFICE.mark_live(role, stamp, res.get("at") or "", by, url)
    if ping:
        PINGER.later(url, v["indexnow_key"], ping)
    return res


def office_name():
    n = (os.environ.get("OAAP_INSTANCE_NAME") or "").strip()
    return n or (site_url().split("://", 1)[-1] or "Redaktion")


def office_publish(s, by):
    role = OFFICE.first_role()
    if not role:
        raise model.OpError("Erst ein Ziel wählen (Reiter „Ziele“).")
    stamp, at = record_version(s, by)
    ship(s, role, stamp, by)
    s = dict(s, published={"rev": s["rev"], "at": at, "by": by, "version": stamp, "target": role})
    save_site(s)
    return s


def promote(by):
    """Die Fassung, die auf Test steht, auf Produktiv (D5: nur diese)."""
    t = OFFICE.load()
    if not t["test"] or not t["production"]:
        raise model.OpError("Übernehmen braucht ein Test- und ein Produktiv-Ziel.")
    vid = (t["live"].get("test") or {}).get("version")
    if not vid:
        raise model.OpError("Auf Test steht noch keine Fassung.")
    try:
        with open(p("history", vid + ".json"), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        raise model.OpError("Die Fassung auf Test gibt es hier nicht mehr – bitte neu auf Test veröffentlichen.")
    m.pop("_version", None)
    return ship(m, "production", vid, by)


def targets_view():
    """Für den Reiter „Ziele“: gebundene Destinationen, Wahl, Stand je Ziel (live gefragt)."""
    t = OFFICE.load()
    out = {"available": [{"name": n, "label": office.label(n)} for n in sorted(office.destinations())],
           "test": t["test"], "production": t["production"], "roles": {}}
    for role in office.ROLES:
        if not t[role]:
            continue
        r = {"name": t[role], "label": office.label(t[role]), "sent": t["live"].get(role)}
        try:
            r["status"] = OFFICE.status(role)
        except model.OpError as e:
            r["error"] = str(e)
        out["roles"][role] = r
    return out


def changed_urls(s, url, new, old, key):
    """Die Adressen, deren Seite sich geändert hat, neu ist oder wegfiel. Ist der
    Schlüssel neu (noch nicht öffentlich), alle -- dann kennt die Suchmaschine noch nichts."""
    href = lambda slug: url + "/" + (slug + "/" if slug else "")           # noqa: E731
    fresh_key = not os.path.exists(os.path.join(old, key + ".txt"))
    out = []
    for page in s["pages"]:
        rel = os.path.join(page["slug"], "index.html") if page["slug"] else "index.html"
        try:
            with open(os.path.join(old, rel), "rb") as a, open(os.path.join(new, rel), "rb") as b:
                same = a.read() == b.read()
        except OSError:
            same = False
        if fresh_key or not same:
            out.append(href(page["slug"]))
    slugs = {pg["slug"] for pg in s["pages"]}
    try:
        gone = [n for n in os.listdir(old) if os.path.isdir(os.path.join(old, n)) and n != "img"
                and model.SLUG_RE.match(n) and n not in slugs]
    except OSError:
        gone = []
    return out + [href(n) for n in sorted(gone)]


# ------------------------------------------------------------------ Editor
def voices_view(s):
    """Die wartenden Stimmen für den Reiter, mit Seite und Baustein in Worten."""
    out = []
    for x in VOICES.all():
        where, ok = "Baustein gibt es im Entwurf nicht mehr", False
        try:
            pg = model.page_of(s, x.get("page"))
            b = model.block_of(pg, x.get("block"))
            where = f"{pg['title']} · {b.get('title') or 'Stimmen'}"
            ok = b["type"] == "quotes"
        except model.OpError:
            pass
        out.append(dict(x, where=where, ok=ok))
    return out


def judge_voice(vid, action):
    """Freigeben = Eintrag im Baustein (im Entwurf, rückgängig machbar), Ablehnen = weg.
    Läuft unter LOCK."""
    if action not in ("accept", "reject"):
        raise model.OpError("Unbekannte Entscheidung.")
    x = VOICES.take(str(vid or ""))
    if x is None:
        raise model.OpError("Diese Stimme gibt es nicht mehr.")
    s = load_site()
    if action == "reject":
        return s
    try:
        s = model.apply(s, {"op": "put_item", "page": x.get("page"), "block": x.get("block"),
                            "values": {k: x.get(k) or "" for k in ("text", "name", "role", "stars")}})
    except model.OpError:
        VOICES.put_back(x)
        raise
    commit(s, None, "Stimme freigegeben")
    return s


def editor_page(s):
    d = s["design"]
    boot = json.dumps({"blocks": [{"type": k, "label": v["label"], "hint": v["hint"]}
                                  for k, v in model.BLOCKS.items()],
                       "fonts": [[k, v[0]] for k, v in model.FONTS.items()],
                       "presets": model.PRESETS, "site_url": site_url(),
                       "templates": templates.catalog(), "fresh": fresh(s),
                       "ai_modes": model.AI_MODES, "mode": MODE}, ensure_ascii=False)
    targets_tab = ('<button type="button" data-tab="targets">Ziele</button>' if MODE == "office" else "")
    targets_panel = ('<section data-panel="targets" hidden><p class="wb-hint">Wohin die Redaktion '
                     'veröffentlicht: eine Test- und eine Produktiv-Ausgabe. Zur Wahl stehen die Destinationen, '
                     'die Ihr Mandant an diese Redaktion gebunden hat (Portal → Destinationen → „Destination aus '
                     'Kopplung“).</p><div id="targets"></div></section>' if MODE == "office" else "")
    body = f"""
<div class="wb-ed">
  <aside class="wb-side">
    <nav class="wb-side-tabs" role="tablist">
      <button type="button" data-tab="blocks" aria-selected="true">Bausteine</button>
      <button type="button" data-tab="page">Seite</button>
      <button type="button" data-tab="pages">Seiten</button>
      <button type="button" data-tab="design">Design</button>
      <button type="button" data-tab="seen">Sichtbarkeit</button>
      <button type="button" data-tab="voices">Stimmen <span id="voicen" class="wb-count" hidden></span></button>
      <button type="button" data-tab="versions">Fassungen</button>
      {targets_tab}
    </nav>
    <section data-panel="blocks"><p class="wb-hint">Ziehen Sie einen Baustein auf die Seite – oder klicken
      Sie ihn an, dann kommt er ans Ende. Texte ändern Sie direkt auf der Seite.</p>
      <div class="wb-palette" id="palette"></div></section>
    <section data-panel="page" hidden><div id="pageform"></div><h3>Prüfung</h3><ul class="wb-checks" id="checks"></ul></section>
    <section data-panel="pages" hidden><ul class="wb-pages" id="pages"></ul>
      <form id="addpage" class="wb-row"><input name="title" placeholder="Neue Seite, z. B. Training" required>
      <button class="oaap-btn">Anlegen</button></form></section>
    <section data-panel="design" hidden><div id="designform"></div></section>
    <section data-panel="seen" hidden><div id="seenform"></div></section>
    <section data-panel="voices" hidden><p class="wb-hint">Stimmen, die Besucher über einen Stimmen-Baustein
      geschickt haben. Freigegeben kommt eine in den Baustein und erscheint nach dem nächsten Veröffentlichen.
      Den Vorgang dazu schließen Sie in den Vorgängen.</p><ul class="wb-voices" id="voices"></ul></section>
    <section data-panel="versions" hidden><p class="wb-hint">Jedes Veröffentlichen legt eine Fassung ab (die
      letzten 20). Holen Sie eine in den Entwurf, sehen Sie sie an und veröffentlichen Sie sie – oder machen Sie
      es mit „Rückgängig“ wieder weg.</p><ul class="wb-versions" id="versions"></ul></section>
    {targets_panel}
  </aside>
  <div class="wb-stage">
    <div class="wb-bar">
      <select id="pagesel" aria-label="Seite"></select>
      <span class="wb-undo"><button type="button" id="undo" disabled title="Rückgängig (Strg+Z)" aria-label="Rückgängig">↶</button><button type="button" id="redo" disabled title="Wiederholen (Strg+Y)" aria-label="Wiederholen">↷</button></span>
      <span class="wb-dev"><button type="button" data-dev="desk" aria-pressed="true" title="Bildschirm">▭</button><button type="button" data-dev="phone" aria-pressed="false" title="Handy">▯</button></span>
      <span id="status" class="wb-status">Gespeichert</span>
      <span id="pubinfo" class="wb-muted"></span>
      <a id="openpub" class="oaap-btn" href="/" target="_blank" rel="noopener">Öffentliche Seite</a>
      <button id="promote" type="button" class="oaap-btn" hidden>Auf Produktiv übernehmen</button>
      <button id="publish" type="button" class="oaap-btn oaap-btn-primary">Veröffentlichen</button>
    </div>
    <div class="wb-frame-wrap"><iframe id="frame" title="Vorschau der Seite"></iframe></div>
  </div>
</div>
<div class="wb-start" id="start" hidden>
  <div class="wb-start-box" role="dialog" aria-modal="true" aria-labelledby="start-h">
    <header class="wb-start-head"><h2 id="start-h">Neue Webseite in drei Schritten</h2>
      <ol class="wb-steps" id="steps"><li>Thema</li><li>Stil</li><li>Name und Farben</li></ol>
      <button type="button" class="wb-start-x" id="start-x" aria-label="Schließen">✕</button></header>
    <div class="wb-start-body" id="start-body"></div>
    <footer class="wb-start-foot"><button type="button" class="oaap-btn" id="start-back">Zurück</button>
      <span class="wb-muted" id="start-note"></span>
      <button type="button" class="oaap-btn oaap-btn-primary" id="start-next">Weiter</button></footer>
  </div>
</div>
<script type="application/json" id="wb-boot">{boot.replace("</", "<\\/")}</script>
<script src="/edit/static/editor.js" defer></script>"""
    return af.page("Editor", body, app=APP_NAME, version=VERSION, product=APP_ID,
                   head='<link rel="stylesheet" href="/edit/static/editor.css">',
                   home="/edit/", obj=f"site:{d['site_name']}")


def outlet_page():
    st = OUTLET.state()
    if st:
        when = st.get("at", "")[:16].replace("T", " ")
        text = (f"Diese Instanz ist eine Ausgabe: Sie liefert aus, was die Redaktion „{st.get('office') or '?'}“ "
                f"schickt. Zuletzt angenommen: Fassung {st.get('version')} am {when} UTC "
                f"({'Test' if st.get('role') == 'test' else 'Produktiv'}). Bearbeitet wird in der Redaktion.")
    else:
        text = ("Diese Instanz ist eine Ausgabe und hat noch nichts angenommen. Ihr Mandant stellt im Portal unter "
                "„Schnittstellen“ ein Abo für die Redaktion aus und gibt es als Kopplung weiter.")
    return af.page("Ausgabe", af.msg(text), app=APP_NAME, version=VERSION, product=APP_ID)


def office_landing():
    return ('<!doctype html><html lang="de"><meta charset="utf-8"><meta name="robots" content="noindex">'
            '<title>Redaktion</title><body style="font:18px system-ui;display:grid;place-items:center;min-height:90vh">'
            '<p>Dies ist eine Redaktion des Webbaukastens. Die Seiten liegen bei ihren Ausgaben. '
            '<a href="/edit/">Zum Editor</a></p>')


def outlet_status():
    pub = load_published() or {}
    return {"mode": MODE, "app_version": VERSION, "site_url": site_url(),
            "site_name": (pub.get("design") or {}).get("site_name") or "", "live": OUTLET.state(),
            "voices_waiting": len(VOICES.all()),
            "limits": {"files": outlet.MAX_FILES, "bytes": outlet.MAX_TOTAL, "file": outlet.MAX_FILE}}


VOICE_KEYS = {"id": 12, "page": 60, "block": 40, "at": 20, "name": 80, "role": 80, "stars": 1, "text": 2000}


def denied_page():
    return af.page("Kein Zugang", af.msg("Den Webbaukasten bearbeitet nur die Administration des Mandanten.",
                                         error=True), app=APP_NAME, version=VERSION, product=APP_ID)


# ------------------------------------------------------------------- HTTP
CTYPES = {".html": "text/html; charset=utf-8", ".xml": "application/xml; charset=utf-8",
          ".txt": "text/plain; charset=utf-8", ".ics": "text/calendar; charset=utf-8",
          ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
          ".webp": "image/webp", ".jpg": "image/jpeg", ".png": "image/png"}


class Handler(BaseHTTPRequestHandler):
    server_version = "webbau"
    sys_version = ""          # keine Python-Version im Server-Kopf (RFC-0140 D8)
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype="text/html; charset=utf-8", extra=None, head_only=False):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if not self.path.startswith("/edit"):
            self.send_header("Content-Security-Policy", PUBLIC_CSP)
        for k, v in (extra or {"Cache-Control": "no-store"}).items():
            self.send_header(k, v)
        self.end_headers()
        if not head_only:
            self.wfile.write(data)

    def json(self, code, obj):
        return self.send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def file(self, path, cache, head_only=False):
        try:
            st = os.stat(path)
        except OSError:
            return False
        etag = f'"{int(st.st_mtime)}-{st.st_size}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return True
        with open(path, "rb") as f:
            data = f.read()
        ext = os.path.splitext(path)[1]
        self.send(200, data, CTYPES.get(ext, "application/octet-stream"),
                  {"Cache-Control": cache, "ETag": etag}, head_only)
        return True

    # -------------------------------------------------------- öffentlich
    def public(self, path, head_only=False):
        root = p("public")
        if MODE == "office":       # die Redaktion liefert keine Seite aus (RFC-0151 §3)
            if path == "/robots.txt":
                return self.send(200, "User-agent: *\nDisallow: /\n", "text/plain; charset=utf-8",
                                 head_only=head_only)
            if path == "/":
                return self.send(200, office_landing(), head_only=head_only)
            return self.not_found(head_only)
        if path == "/robots.txt":
            if self.file(os.path.join(root, "robots.txt"), "max-age=300", head_only):
                return
            return self.send(200, render.robots_txt(None, site_url()), "text/plain; charset=utf-8",
                             {"Cache-Control": "max-age=300"}, head_only)
        if path in ("/llms.txt", "/feed.xml", "/termine.ics") or KEY_PATH.match(path):
            if self.file(os.path.join(root, path[1:]), "max-age=300", head_only):
                return
            return self.send(404, "Nicht gefunden.", "text/plain; charset=utf-8", head_only=head_only)
        if not os.path.isdir(root):
            # Vorprüfung 15.12.: nur die Startseite ist der Platzhalter; jeder
            # andere Pfad antwortete 200 und sah für Suchmaschinen wie eine Seite aus
            if path != "/":
                return self.not_found(head_only)
            return self.send(200, render.render_placeholder(), extra={"Cache-Control": "no-store"},
                             head_only=head_only)
        if path.startswith("/img/"):
            name = path[5:]
            if model.IMG_RE.match(name) and self.file(os.path.join(root, "img", name),
                                                       "public, max-age=31536000, immutable", head_only):
                return
            return self.send(404, "Nicht gefunden.", "text/plain; charset=utf-8", head_only=head_only)
        if path == "/sitemap.xml" and self.file(os.path.join(root, "sitemap.xml"), "max-age=300", head_only):
            return
        slug = path.strip("/")
        if slug and not model.SLUG_RE.match(slug):
            return self.not_found(head_only)
        if slug and not path.endswith("/"):
            return self.send(301, "", extra={"Location": path + "/", "Cache-Control": "max-age=300"},
                             head_only=head_only)
        f = os.path.join(root, slug, "index.html") if slug else os.path.join(root, "index.html")
        if not self.file(f, "no-cache", head_only):
            return self.not_found(head_only)

    def not_found(self, head_only=False):
        return self.send(404, '<!doctype html><html lang="de"><meta charset="utf-8"><title>Nicht gefunden</title>'
                         '<body style="font:18px system-ui;display:grid;place-items:center;min-height:90vh">'
                         '<p>Diese Seite gibt es nicht. <a href="/">Zur Startseite</a></p>',
                         head_only=head_only)

    # ------------------------------------------------------- Formular
    def sender(self):
        fwd = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        return fwd or self.client_address[0]

    def form_answer(self, code, site, title, text, back_title, back_href):
        if site:
            html_ = render.render_message(site, title, text, back_title, back_href)
        else:
            html_ = render.render_placeholder()
        return self.send(code, html_, extra={"Cache-Control": "no-store"})

    def form_send(self):
        site = load_published()
        back = "/"
        try:
            if "application/x-www-form-urlencoded" not in (self.headers.get("Content-Type") or ""):
                raise forms.Refused("Das Formular kam nicht vollständig an.")
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > FORM_BODY_LIMIT:
                raise forms.Refused("Die Nachricht ist zu lang.")
            raw = parse_qs(self.rfile.read(n).decode("utf-8", "replace"), keep_blank_values=True)
            f = {k: v[0] for k, v in raw.items() if v}
            page, block = forms.find_form(site, f.get("p", ""), f.get("b", ""))
            back = render.page_href(render.Ctx(), page["slug"]) + f"#formular-{block['id']}"
            thanks = "/_form/danke?p=" + quote(page["slug"]) + "&b=" + quote(block["id"])
            if f.get("website"):
                # Köder gefüllt: so tun, als sei alles gut, und nichts weitergeben.
                return self.send(303, "", extra={"Location": thanks, "Cache-Control": "no-store"})
            v = forms.check(f)
            LIMITER.hit(self.sender())
            if MODE == "outlet" and OUTLET.role() == "test":      # RFC-0151 D4
                return self.send(303, "", extra={"Location": thanks + "&t=1", "Cache-Control": "no-store"})
            ok = CASES.submit(forms.case_of(site, page, block, v))
            print(f"Formular {page['slug'] or '-'}/{block['id']}: "
                  + ("Vorgang angelegt" if ok else "wartet im Ausgang"), flush=True)
            return self.send(303, "", extra={"Location": thanks, "Cache-Control": "no-store"})
        except forms.Refused as e:
            code = 429 if isinstance(e, forms.Busy) else 400
            return self.form_answer(code, site, "Das hat nicht geklappt",
                                    f"{e}\n\nIhre Eingaben sind noch da, wenn Sie im Browser zurückgehen.",
                                    "Zurück", back)

    def voice_send(self):
        """Eine Stimme von der Seite: wartet in /data/voices.json auf Freigabe, der
        Vorgang meldet sie der Administration."""
        site = load_published()
        back = "/"
        try:
            if "application/x-www-form-urlencoded" not in (self.headers.get("Content-Type") or ""):
                raise forms.Refused("Das Formular kam nicht vollständig an.")
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > FORM_BODY_LIMIT:
                raise forms.Refused("Der Text ist zu lang.")
            raw = parse_qs(self.rfile.read(n).decode("utf-8", "replace"), keep_blank_values=True)
            f = {k: v[0] for k, v in raw.items() if v}
            page, block = forms.find_form(site, f.get("p", ""), f.get("b", ""), "quotes")
            back = render.page_href(render.Ctx(), page["slug"])
            thanks = "/_form/danke?k=v&p=" + quote(page["slug"]) + "&b=" + quote(block["id"])
            if f.get("website"):
                return self.send(303, "", extra={"Location": thanks, "Cache-Control": "no-store"})
            v = forms.check_voice(f)
            LIMITER.hit(self.sender())
            if MODE == "outlet" and OUTLET.role() == "test":
                return self.send(303, "", extra={"Location": thanks + "&t=1", "Cache-Control": "no-store"})
            vid = VOICES.add(page, block, v)
            url = site_url()
            ok = CASES.submit(forms.case_of_voice(site, page, block, v, vid, url + "/edit/" if url else ""))
            print(f"Stimme {page['slug'] or '-'}/{block['id']}: wartet auf Freigabe, "
                  + ("Vorgang angelegt" if ok else "Meldung im Ausgang"), flush=True)
            return self.send(303, "", extra={"Location": thanks, "Cache-Control": "no-store"})
        except forms.Refused as e:
            code = 429 if isinstance(e, forms.Busy) else 400
            return self.form_answer(code, site, "Das hat nicht geklappt",
                                    f"{e}\n\nIhre Eingaben sind noch da, wenn Sie im Browser zurückgehen.",
                                    "Zurück", back)

    def process_send(self):
        """0.11.0 (RFC-0152 Stufe 3): ein Startformular von der Seite -> ein Vorgang mit
        Prozess. Köder, Bremse, Ausgang und Einwilligung wie beim Kontaktformular."""
        site = load_published()
        back = "/"
        try:
            if "application/x-www-form-urlencoded" not in (self.headers.get("Content-Type") or ""):
                raise forms.Refused("Das Formular kam nicht vollständig an.")
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > FORM_BODY_LIMIT:
                raise forms.Refused("Die Angaben sind zu lang.")
            raw = parse_qs(self.rfile.read(n).decode("utf-8", "replace"), keep_blank_values=True)
            f = {k: v[0] for k, v in raw.items() if v}
            page, block = forms.find_form(site, f.get("p", ""), f.get("b", ""), "process")
            back = render.page_href(render.Ctx(), page["slug"]) + f"#formular-{block['id']}"
            thanks = "/_form/danke?k=p&p=" + quote(page["slug"]) + "&b=" + quote(block["id"])
            if f.get("website"):
                return self.send(303, "", extra={"Location": thanks, "Cache-Control": "no-store"})
            vals = forms.check_process(block.get("form"), f)
            LIMITER.hit(self.sender())
            if MODE == "outlet" and OUTLET.role() == "test":      # RFC-0151 D4
                return self.send(303, "", extra={"Location": thanks + "&t=1", "Cache-Control": "no-store"})
            case, fallback = forms.case_of_process(site, page, block, vals)
            ok = CASES.submit(case, fallback)
            print(f"Prozessformular {page['slug'] or '-'}/{block['id']} ({case['process']} "
                  f"V{case['version']}): " + ("an die Vorgänge" if ok else "wartet im Ausgang"), flush=True)
            return self.send(303, "", extra={"Location": thanks, "Cache-Control": "no-store"})
        except forms.Refused as e:
            code = 429 if isinstance(e, forms.Busy) else 400
            return self.form_answer(code, site, "Das hat nicht geklappt",
                                    f"{e}\n\nIhre Eingaben sind noch da, wenn Sie im Browser zurückgehen.",
                                    "Zurück", back)

    def form_thanks(self):
        site = load_published()
        q = parse_qs(urlparse(self.path).query)
        voice = (q.get("k") or [""])[0] == "v"
        proc = (q.get("k") or [""])[0] == "p"
        text = ("Danke für Ihre Stimme! Sie erscheint auf der Seite, sobald wir sie freigegeben haben." if voice
                else "Danke! Ihre Nachricht ist angekommen.")
        back = "/"
        try:
            page, block = forms.find_form(site, (q.get("p") or [""])[0], (q.get("b") or [""])[0],
                                          "quotes" if voice else "process" if proc else "form")
            if not voice:
                text = block.get("thanks") or "Danke! Ihre Nachricht ist angekommen. Wir melden uns bald."
            back = render.page_href(render.Ctx(), page["slug"])
        except forms.Refused:
            pass
        if (q.get("t") or [""])[0] == "1":
            text += "\n\nTestseite: Es wurde nichts verschickt."
        return self.form_answer(200, site, "Stimme gesendet" if voice else "Nachricht gesendet", text,
                                "Zurück zur Seite", back)

    # ----------------------------------------------------------- Editor
    def do_HEAD(self):
        path = urlparse(self.path).path
        if path.startswith("/edit"):
            return self.send(405, "", "text/plain; charset=utf-8", {"Allow": "GET, POST"}, True)
        return self.public(path, head_only=True)

    # --------------------------------------------- Ausgabe (RFC-0151 §5)
    def outlet_api(self, method, path):
        if MODE != "outlet":
            return self.json(404, {"error": "Diese Instanz ist keine Ausgabe (WEBBAU_MODE)."})
        user = (self.headers.get("X-OAAP-User") or "").strip()
        if not user.startswith("api:"):
            return self.json(403, {"error": "Nur für die Redaktion, mit dem Schlüssel eines Abos."})
        sub = path[len("/_ausgabe/v1"):]
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        try:
            if method == "GET" and sub == "/status":
                return self.json(200, outlet_status())
            if method == "GET" and sub == "/voices":
                return self.json(200, {"voices": VOICES.all()})
            if method == "PUT" and sub.startswith("/blob/"):
                sha = sub[len("/blob/"):]
                size = OUTLET.size_of(sha) if outlet.SHA_RE.match(sha) else None
                if size is None or n != size:
                    self.close_connection = True
                    raise outlet.Refused("Diese Datei steht so nicht im Plan.")
                OUTLET.put_blob(sha, self.rfile.read(n))
                return self.json(200, {"ok": True})
            if method != "POST":
                return self.json(405, {"error": "Methode nicht erlaubt."})
            if n < 0 or n > 1024 * 1024:
                self.close_connection = True
                raise outlet.Refused("Anfrage zu groß.")
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                raise outlet.Refused("Kein JSON.")
            with LOCK:
                if sub == "/plan":
                    return self.json(200, OUTLET.plan(body))
                if sub == "/activate":
                    st = OUTLET.activate(str(body.get("version") or ""))
                    print(f"Ausgabe: Fassung {st['version']} ({st['role']}) von {st['office'] or '?'} über {user} "
                          f"angenommen, {st['files']} Dateien", flush=True)
                    return self.json(200, st)
                m = re.fullmatch(r"/voices/([0-9a-f]{12})/take", sub)
                if m:
                    return self.json(200, {"voice": VOICES.take(m.group(1))})
                if sub == "/voices/put-back":
                    x = body.get("voice")
                    if not isinstance(x, dict) or not re.fullmatch(r"[0-9a-f]{12}", str(x.get("id") or "")):
                        raise outlet.Refused("Stimme erwartet.")
                    VOICES.put_back({k: str(x.get(k) or "")[:lim] for k, lim in VOICE_KEYS.items()})
                    return self.json(200, {"ok": True})
        except outlet.Refused as e:
            return self.json(400, {"error": str(e)})
        return self.json(404, {"error": "Unbekannt."})

    def do_PUT(self):
        path = urlparse(self.path).path
        if path.startswith("/_ausgabe/v1/"):
            return self.outlet_api("PUT", path)
        self.close_connection = True
        return self.send(405, "", "text/plain; charset=utf-8", {"Allow": "GET, HEAD, POST"})

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/_ausgabe/v1/"):
            return self.outlet_api("GET", path)
        if path == "/mcp":
            return DOOR.serve(self)
        if path == "/healthz":
            return self.json(200, {"status": "ok", "version": VERSION, "mode": MODE})
        if path == "/_form/danke":
            return self.form_thanks()
        if not path.startswith("/edit"):
            return self.public(path)
        if path == "/edit":
            return self.send(301, "", extra={"Location": "/edit/"})
        if path.startswith("/edit/static/"):
            name = path[len("/edit/static/"):]
            if re.fullmatch(r"[a-z]+\.(?:js|css)", name) and self.file(os.path.join(STATIC, name), "no-cache"):
                return
            return self.send(404, "Nicht gefunden.", "text/plain; charset=utf-8")
        w = who(self.headers)
        if not w["admin"]:
            return self.send(403, denied_page())
        if MODE == "outlet":
            return self.send(200, outlet_page())
        if path == "/edit/":
            return self.send(200, editor_page(load_site()))
        if path.startswith("/edit/media/"):
            name = path[len("/edit/media/"):]
            if model.IMG_RE.match(name) and self.file(p("media", name), "private, max-age=86400"):
                return
            return self.send(404, "Nicht gefunden.", "text/plain; charset=utf-8")
        if path.startswith("/edit/preview/"):
            slug = path[len("/edit/preview/"):].strip("/")
            s = load_site()
            try:
                page = model.page_of(s, slug)
            except model.OpError:
                return self.send(404, "Diese Seite gibt es nicht (mehr).", "text/plain; charset=utf-8")
            ctx = render.Ctx(edit=True, base="/edit/preview/", media="/edit/media/", site_url=site_url(),
                             assets="/edit/static/", cases=CASES.info())
            ctx.voices = VOICES.counts()
            return self.send(200, render.render_page(s, page, ctx),
                             extra={"Cache-Control": "no-store", "X-Frame-Options": "SAMEORIGIN"})
        if path == "/edit/api/site":
            s = load_site()
            return self.json(200, {"site": s, "checks": self.all_checks(s), "site_url": site_url(),
                                   "history": UNDO.counts(), "indexnow": PINGER.status(), "mode": MODE,
                                   "targets": OFFICE.load() if MODE == "office" else None})
        if path == "/edit/api/targets" and MODE == "office":
            return self.json(200, targets_view())
        if path == "/edit/api/versions":
            return self.json(200, {"versions": versions()})
        if path == "/edit/api/voices":
            return self.json(200, {"voices": voices_view(load_site())})
        if path == "/edit/template-preview":
            try:
                html_ = template_preview(parse_qs(urlparse(self.path).query))
            except model.OpError as e:
                return self.send(400, str(e), "text/plain; charset=utf-8")
            return self.send(200, html_, extra={"Cache-Control": "no-store", "X-Frame-Options": "SAMEORIGIN"})
        return self.send(404, "Nicht gefunden.", "text/plain; charset=utf-8")

    @staticmethod
    def all_checks(s):
        url = site_url()
        cases = CASES.info() if any(b["type"] in ("form", "process") or (b["type"] == "quotes" and b.get("collect"))
                                    for pg in s["pages"] for b in pg["blocks"]) else None
        return {pg["slug"]: render.checks(s, pg, url, cases) for pg in s["pages"]}

    def do_POST(self):
        path = urlparse(self.path).path
        if path.startswith("/_ausgabe/v1/"):
            return self.outlet_api("POST", path)
        if path == "/mcp":
            return DOOR.serve(self)
        if path == render.FORM_ACTION:
            return self.form_send()
        if path == render.VOICE_ACTION:
            return self.voice_send()
        if path == render.PROCESS_ACTION:
            return self.process_send()
        if not path.startswith("/edit/api/"):
            return self.send(405, "", "text/plain; charset=utf-8", {"Allow": "GET, HEAD"})
        w = who(self.headers)
        if not w["admin"]:
            return self.json(403, {"error": "Nur die Administration des Mandanten."})
        if MODE == "outlet":
            return self.json(403, {"error": "Diese Instanz ist eine Ausgabe – bearbeitet wird in der Redaktion."})
        # Gegen fremde Seiten: eigener Kopf + JSON (ein Formular kann beides nicht).
        if self.headers.get("X-Webbau") != "1" or "json" not in (self.headers.get("Content-Type") or ""):
            return self.json(400, {"error": "Anfrage ohne Kennung des Editors."})
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > BODY_LIMIT:
            return self.json(413, {"error": "Zu groß."})
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self.json(400, {"error": "Kein JSON."})
        try:
            with LOCK:
                if path == "/edit/api/op":
                    s = load_site()
                    base = body.get("rev")
                    if base is not None and int(base) != s["rev"] and body.get("op") != "set_field":
                        return self.json(409, {"error": "Die Seite wurde inzwischen geändert – bitte neu laden.",
                                               "site": s})
                    s = model.apply(s, body)
                    label = FIELD_LABEL.get(body.get("path")) if body.get("op") == "set_field" else None
                    commit(s, op_key(body), label or OP_LABEL.get(body.get("op"), "Änderung"))
                    return self.json(200, {"site": s, "checks": self.all_checks(s), "history": UNDO.counts(),
                                           "new_block": body.get("_new"), "slug": body.get("_slug")})
                if path in ("/edit/api/undo", "/edit/api/redo"):
                    s = UNDO.step(load_site(), back=path.endswith("undo"))
                    if s is None:
                        return self.json(409, {"error": "Nichts mehr " + ("rückgängig zu machen."
                                                                          if path.endswith("undo") else "zu wiederholen."),
                                               "history": UNDO.counts()})
                    save_site(s)
                    return self.json(200, {"site": s, "checks": self.all_checks(s), "history": UNDO.counts()})
                if path == "/edit/api/start":
                    s = start(body)
                    return self.json(200, {"site": s, "checks": self.all_checks(s), "history": UNDO.counts()})
                if path == "/edit/api/restore":
                    s = restore(body.get("id"), w["user"])
                    return self.json(200, {"site": s, "checks": self.all_checks(s), "history": UNDO.counts()})
                if path == "/edit/api/voice":
                    s = judge_voice(body.get("id"), body.get("action"))
                    return self.json(200, {"site": s, "checks": self.all_checks(s), "history": UNDO.counts(),
                                           "voices": voices_view(s)})
                if path == "/edit/api/upload":
                    img = store_image(body)
                    return self.json(200, {"image": img})
                if path == "/edit/api/publish":
                    s = publish(load_site(), w["user"])
                    return self.json(200, {"site": s, "checks": self.all_checks(s), "history": UNDO.counts(),
                                           "versions": versions(), "indexnow": PINGER.status(),
                                           "targets": OFFICE.load() if MODE == "office" else None})
                if path == "/edit/api/targets" and MODE == "office":
                    OFFICE.set_targets(body.get("test"), body.get("production"))
                    return self.json(200, {"targets_view": targets_view(), "targets": OFFICE.load()})
                if path == "/edit/api/promote" and MODE == "office":
                    res = promote(w["user"])
                    return self.json(200, {"result": res, "targets": OFFICE.load()})
        except model.OpError as e:
            return self.json(400, {"error": str(e)})
        return self.json(404, {"error": "Unbekannt."})


import door  # noqa: E402 -- braucht die Funktionen oben
DOOR = door.build(sys.modules[__name__])
CASES = forms.Cases(os.environ.get("OAAP_CASES_URL", ""), os.environ.get("OAAP_CASES_KEY", ""), p("outbox"))
LIMITER = forms.Limiter()
UNDO = undo.History(p("undo.json"))
PINGER = indexnow.Pinger(p("indexnow.json"))
OUTLET = outlet.Outlet(DATA)
OFFICE = office.Office(DATA)
VOICES = office.RemoteVoices(OFFICE) if MODE == "office" else forms.Voices(p("voices.json"))
KEY_PATH = re.compile(r"^/[0-9a-f]{32}\.txt$")


def main():
    os.makedirs(DATA, exist_ok=True)
    CASES.start_retry()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"{APP_NAME} {VERSION} auf :{PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
