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
legt daraus einen Vorgang im Mandanten an (webbau/forms.py, runtime 2.24).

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
from webbau import forms, model, render

APP_NAME = "Webbaukasten"
APP_ID = "webbau"
VERSION = "0.3.0"
PORT = int(os.environ.get("PORT", "8000"))
DATA = os.environ.get("WEBBAU_DATA_DIR", "/data")
HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
BODY_LIMIT = 12 * 1024 * 1024
IMG_MAX = 4 * 1024 * 1024
ADMIN_ROLES = {"admin", "tenant_admin", "server_admin"}
LOCK = threading.Lock()
FORM_BODY_LIMIT = 32 * 1024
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
        s = model.empty_site(os.environ.get("WEBBAU_SITE_NAME") or "Unser Verein")
        save_site(s)
        return s


def save_site(s):
    os.makedirs(DATA, exist_ok=True)
    write_atomic(p("site.json"), json.dumps(s, ensure_ascii=False, indent=1))


def load_published():
    """Die zuletzt veröffentlichte Fassung (für das Formular), None vor dem ersten Mal."""
    try:
        with open(p("published.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def site_url():
    """Die öffentliche Adresse: WEBBAU_SITE_URL, sonst der erste Name der Instanz
    (OAAP_INSTANCE_NAMES nennt immer https, runtime 2.8.1)."""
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
def publish(s, by):
    url = site_url()
    ctx = render.Ctx(edit=False, base="/", media="/img/", site_url=url)
    new = p("public.new")
    shutil.rmtree(new, ignore_errors=True)
    os.makedirs(os.path.join(new, "img"))
    for page in s["pages"]:
        d = os.path.join(new, page["slug"]) if page["slug"] else new
        os.makedirs(d, exist_ok=True)
        write_atomic(os.path.join(d, "index.html"), render.render_page(s, page, ctx))
    for name in model.images_in(s):
        src = p("media", name)
        if os.path.exists(src):
            shutil.copyfile(src, os.path.join(new, "img", name))
    sm = render.sitemap(s, url)
    if sm:
        write_atomic(os.path.join(new, "sitemap.xml"), sm)
    old = p("public.old")
    shutil.rmtree(old, ignore_errors=True)
    if os.path.isdir(p("public")):
        os.rename(p("public"), old)
    os.rename(new, p("public"))
    shutil.rmtree(old, ignore_errors=True)
    os.makedirs(p("history"), exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    write_atomic(p("history", f"{stamp}.json"), json.dumps(s, ensure_ascii=False))
    write_atomic(p("published.json"), json.dumps(s, ensure_ascii=False))
    for old_v in sorted(os.listdir(p("history")))[:-20]:     # die letzten 20 Fassungen
        os.remove(p("history", old_v))
    s = dict(s, published={"rev": s["rev"], "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                           "by": by})
    save_site(s)
    return s


# ------------------------------------------------------------------ Editor
def editor_page(s):
    d = s["design"]
    boot = json.dumps({"blocks": [{"type": k, "label": v["label"], "hint": v["hint"]}
                                  for k, v in model.BLOCKS.items()],
                       "fonts": [[k, v[0]] for k, v in model.FONTS.items()],
                       "presets": model.PRESETS, "site_url": site_url()}, ensure_ascii=False)
    body = f"""
<div class="wb-ed">
  <aside class="wb-side">
    <nav class="wb-side-tabs" role="tablist">
      <button type="button" data-tab="blocks" aria-selected="true">Bausteine</button>
      <button type="button" data-tab="page">Seite</button>
      <button type="button" data-tab="pages">Seiten</button>
      <button type="button" data-tab="design">Design</button>
    </nav>
    <section data-panel="blocks"><p class="wb-hint">Ziehen Sie einen Baustein auf die Seite – oder klicken
      Sie ihn an, dann kommt er ans Ende. Texte ändern Sie direkt auf der Seite.</p>
      <div class="wb-palette" id="palette"></div></section>
    <section data-panel="page" hidden><div id="pageform"></div><h3>Prüfung</h3><ul class="wb-checks" id="checks"></ul></section>
    <section data-panel="pages" hidden><ul class="wb-pages" id="pages"></ul>
      <form id="addpage" class="wb-row"><input name="title" placeholder="Neue Seite, z. B. Training" required>
      <button class="oaap-btn">Anlegen</button></form></section>
    <section data-panel="design" hidden><div id="designform"></div></section>
  </aside>
  <div class="wb-stage">
    <div class="wb-bar">
      <select id="pagesel" aria-label="Seite"></select>
      <span class="wb-dev"><button type="button" data-dev="desk" aria-pressed="true" title="Bildschirm">▭</button><button type="button" data-dev="phone" aria-pressed="false" title="Handy">▯</button></span>
      <span id="status" class="wb-status">Gespeichert</span>
      <span id="pubinfo" class="wb-muted"></span>
      <a id="openpub" class="oaap-btn" href="/" target="_blank" rel="noopener">Öffentliche Seite</a>
      <button id="publish" type="button" class="oaap-btn oaap-btn-primary">Veröffentlichen</button>
    </div>
    <div class="wb-frame-wrap"><iframe id="frame" title="Vorschau der Seite"></iframe></div>
  </div>
</div>
<script type="application/json" id="wb-boot">{boot.replace("</", "<\\/")}</script>
<script src="/edit/static/editor.js" defer></script>"""
    return af.page("Editor", body, app=APP_NAME, version=VERSION, product=APP_ID,
                   head='<link rel="stylesheet" href="/edit/static/editor.css">',
                   home="/edit/", obj=f"site:{d['site_name']}")


def denied_page():
    return af.page("Kein Zugang", af.msg("Den Webbaukasten bearbeitet nur die Administration des Mandanten.",
                                         error=True), app=APP_NAME, version=VERSION, product=APP_ID)


# ------------------------------------------------------------------- HTTP
CTYPES = {".html": "text/html; charset=utf-8", ".xml": "application/xml; charset=utf-8",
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
        if path in ("/robots.txt",):
            sm = site_url()
            txt = "User-agent: *\nAllow: /\nDisallow: /edit/\n" + (f"Sitemap: {sm}/sitemap.xml\n" if sm else "")
            return self.send(200, txt, "text/plain; charset=utf-8", {"Cache-Control": "max-age=3600"}, head_only)
        if not os.path.isdir(root):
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
            ok = CASES.submit(forms.case_of(site, page, block, v))
            print(f"Formular {page['slug'] or '-'}/{block['id']}: "
                  + ("Vorgang angelegt" if ok else "wartet im Ausgang"), flush=True)
            return self.send(303, "", extra={"Location": thanks, "Cache-Control": "no-store"})
        except forms.Refused as e:
            code = 429 if isinstance(e, forms.Busy) else 400
            return self.form_answer(code, site, "Das hat nicht geklappt",
                                    f"{e}\n\nIhre Eingaben sind noch da, wenn Sie im Browser zurückgehen.",
                                    "Zurück", back)

    def form_thanks(self):
        site = load_published()
        q = parse_qs(urlparse(self.path).query)
        text, back = "Danke! Ihre Nachricht ist angekommen.", "/"
        try:
            page, block = forms.find_form(site, (q.get("p") or [""])[0], (q.get("b") or [""])[0])
            text = block.get("thanks") or "Danke! Ihre Nachricht ist angekommen. Wir melden uns bald."
            back = render.page_href(render.Ctx(), page["slug"])
        except forms.Refused:
            pass
        return self.form_answer(200, site, "Nachricht gesendet", text, "Zurück zur Seite", back)

    # ----------------------------------------------------------- Editor
    def do_HEAD(self):
        path = urlparse(self.path).path
        if path.startswith("/edit"):
            return self.send(405, "", "text/plain; charset=utf-8", {"Allow": "GET, POST"}, True)
        return self.public(path, head_only=True)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/mcp":
            return DOOR.serve(self)
        if path == "/healthz":
            return self.json(200, {"status": "ok", "version": VERSION})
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
            return self.send(200, render.render_page(s, page, ctx),
                             extra={"Cache-Control": "no-store", "X-Frame-Options": "SAMEORIGIN"})
        if path == "/edit/api/site":
            s = load_site()
            return self.json(200, {"site": s, "checks": self.all_checks(s), "site_url": site_url()})
        return self.send(404, "Nicht gefunden.", "text/plain; charset=utf-8")

    @staticmethod
    def all_checks(s):
        url = site_url()
        cases = CASES.info() if any(b["type"] == "form" for pg in s["pages"] for b in pg["blocks"]) else None
        return {pg["slug"]: render.checks(s, pg, url, cases) for pg in s["pages"]}

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/mcp":
            return DOOR.serve(self)
        if path == render.FORM_ACTION:
            return self.form_send()
        if not path.startswith("/edit/api/"):
            return self.send(405, "", "text/plain; charset=utf-8", {"Allow": "GET, HEAD"})
        w = who(self.headers)
        if not w["admin"]:
            return self.json(403, {"error": "Nur die Administration des Mandanten."})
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
                    save_site(s)
                    return self.json(200, {"site": s, "checks": self.all_checks(s),
                                           "new_block": body.get("_new"), "slug": body.get("_slug")})
                if path == "/edit/api/upload":
                    img = store_image(body)
                    return self.json(200, {"image": img})
                if path == "/edit/api/publish":
                    s = publish(load_site(), w["user"])
                    return self.json(200, {"site": s, "checks": self.all_checks(s)})
        except model.OpError as e:
            return self.json(400, {"error": str(e)})
        return self.json(404, {"error": "Unbekannt."})


import door  # noqa: E402 -- braucht die Funktionen oben
DOOR = door.build(sys.modules[__name__])
CASES = forms.Cases(os.environ.get("OAAP_CASES_URL", ""), os.environ.get("OAAP_CASES_KEY", ""), p("outbox"))
LIMITER = forms.Limiter()


def main():
    os.makedirs(DATA, exist_ok=True)
    CASES.start_retry()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"{APP_NAME} {VERSION} auf :{PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
