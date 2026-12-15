"""Tests des Webbaukastens: Modell, Renderer, HTTP Ende zu Ende. Aufruf: py -3 test_webbau.py"""
import base64
import datetime
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="webbau-")
os.environ["WEBBAU_DATA_DIR"] = TMP
os.environ["WEBBAU_SITE_URL"] = "https://verein.example"

from webbau import forms, model, render  # noqa: E402
import app  # noqa: E402

FAILS = []
COUNT = [0]


def check(name, cond, detail=""):
    COUNT[0] += 1
    if not cond:
        FAILS.append(f"{name} {detail}")
        print("FAIL", name, detail)


def raises(fn, *a):
    try:
        fn(*a)
    except model.OpError as e:
        return str(e)
    return None


# ------------------------------------------------------------------ Modell
s = model.empty_site("TV Test")
home = s["pages"][0]
check("drei Seiten", [p["slug"] for p in s["pages"]] == ["", "impressum", "datenschutz"])
s2 = model.apply(s, {"op": "add_block", "page": "", "type": "cards", "at": 1})
check("apply kopiert", len(s["pages"][0]["blocks"]) == 4 and len(s2["pages"][0]["blocks"]) == 5)
check("rev zählt", s2["rev"] == s["rev"] + 1)
check("an Position", s2["pages"][0]["blocks"][1]["type"] == "cards")
bid = s2["pages"][0]["blocks"][1]["id"]
s3 = model.apply(s2, {"op": "move_block", "page": "", "block": bid, "to": 4})
check("verschieben nach unten", [b["type"] for b in s3["pages"][0]["blocks"]].index("cards") == 3)
s3 = model.apply(s3, {"op": "move_block", "page": "", "block": bid, "to": 0})
check("verschieben nach oben", s3["pages"][0]["blocks"][0]["id"] == bid)
s3 = model.apply(s3, {"op": "set_field", "page": "", "block": bid, "path": "items.0.name", "value": "Anna\nB"})
check("Zeile ohne Umbruch", s3["pages"][0]["blocks"][0]["items"][0]["name"] == "Anna B")
check("unbekannter Baustein", raises(model.apply, s, {"op": "add_block", "page": "", "type": "script"}))
check("unbekanntes Feld", raises(model.apply, s3, {"op": "set_field", "page": "", "block": bid, "path": "items.0.evil",
                                                   "value": "x"}))
check("Eintrag außerhalb", raises(model.apply, s3, {"op": "set_field", "page": "", "block": bid,
                                                    "path": "items.9.name", "value": "x"}))
check("javascript-Link abgelehnt", raises(model.clean_link, "javascript:alert(1)"))
check("//-Link abgelehnt", raises(model.clean_link, "//evil.example"))
check("Seitenname wird Link", model.clean_link("training") == "/training/")
check("Domain bekommt https", model.clean_link("example.org") == "https://example.org")
check("Datum geprüft", raises(model.clean_date, "19.12.2026"))
check("Bild nur eigene Namen", raises(model.clean_image, {"src": "../site.json", "w": 1, "h": 1}))
check("Farbe geprüft", raises(model.apply, s, {"op": "set_design", "primary": "red"}))
check("Startseite bleibt", raises(model.apply, s, {"op": "delete_page", "page": ""}))
check("Impressum bleibt", raises(model.apply, s, {"op": "delete_page", "page": "impressum"}))
s4 = model.apply(s, {"op": "add_page", "title": "Über uns"})
check("neue Seite vor Impressum", [p["slug"] for p in s4["pages"]][1] == "ueber-uns")
s4 = model.apply(s4, {"op": "add_page", "title": "Über uns"})
check("Adresse eindeutig", any(p["slug"] == "ueber-uns-2" for p in s4["pages"]))
check("reservierte Adresse", raises(model.apply, s4, {"op": "set_page", "page": "ueber-uns", "slug": "edit"}))
check("doppelte Adresse", raises(model.apply, s4, {"op": "set_page", "page": "ueber-uns-2", "slug": "ueber-uns"}))
check("Impressum-Adresse fest", model.apply(s4, {"op": "set_page", "page": "impressum", "slug": "x"})["pages"][-2]["slug"]
      == "impressum")

# ------------------------------------------------------------------ Renderer
TODAY = datetime.date(2026, 12, 12)
pub = render.Ctx(edit=False, site_url="https://verein.example", today=TODAY)
ed = render.Ctx(edit=True, base="/edit/preview/", media="/edit/media/", assets="/edit/static/", today=TODAY)
x = model.apply(s, {"op": "set_field", "page": "", "block": home["blocks"][0]["id"], "path": "title",
                    "value": '<script>alert(1)</script>'})
ev = x["pages"][0]["blocks"][2]
x = model.apply(x, {"op": "set_field", "page": "", "block": ev["id"], "path": "items.0.title", "value": "Vorbei"})
x = model.apply(x, {"op": "set_field", "page": "", "block": ev["id"], "path": "items.0.date", "value": "2026-12-01"})
x = model.apply(x, {"op": "add_item", "page": "", "block": ev["id"]})
x = model.apply(x, {"op": "set_field", "page": "", "block": ev["id"], "path": "items.1.title", "value": "Heimspiel"})
x = model.apply(x, {"op": "set_field", "page": "", "block": ev["id"], "path": "items.1.date", "value": "2026-12-19"})
x = model.apply(x, {"op": "set_field", "page": "", "block": ev["id"], "path": "items.1.time", "value": "18.00"})
x = model.apply(x, {"op": "add_block", "page": "", "type": "cta"})
h = render.render_page(x, x["pages"][0], pub)
check("Titel escaped", "<script>alert" not in h and "&lt;script&gt;" in h)
check("kein Skript außer JSON-LD", h.count("<script") == h.count('<script type="application/ld+json">'))
check("kein data-wb", "data-wb" not in h)
check("Canonical", '<link rel="canonical" href="https://verein.example/">' in h)
check("vergangener Termin fällt weg", "Vorbei" not in h and "Heimspiel" in h)
check("Event mit Uhrzeit", '"startDate": "2026-12-19T18:00"' in h)
check("leerer Aufruf fehlt", 'class="wb-b wb-b-cta"' not in h)
check("Impressum in Fußzeile", 'href="/impressum/"' in h and 'href="/datenschutz/"' in h)
check("eine h1", h.count("<h1") == 1)
ld = h.split('<script type="application/ld+json">')[1].split("</script>")[0]
check("JSON-LD ohne </", "</" not in ld)
he = render.render_page(x, x["pages"][0], ed)
check("Vorschau markiert", "data-wb-block" in he and 'data-wb-f="title"' in he)
check("Vorschau noindex", 'name="robots" content="noindex"' in he)
check("Vorschau zeigt Vergangenes", "Vorbei" in he)
check("Vorschau Skript", "/edit/static/inpage.js" in he)
check("Vorschau Links in Vorschau", 'href="/edit/preview/impressum/"' in he)
ck = dict((t, l) for l, t in render.checks(x, x["pages"][0], "https://verein.example"))
check("Prüfung: Beschreibung fehlt", any("Beschreibung fehlt" in t for t in ck))
imp = render.checks(x, x["pages"][1], "x")
check("Prüfung: Impressum Platzhalter", any("Platzhalter" in t for _, t in imp))
check("Sitemap", "https://verein.example/impressum/" in render.sitemap(x, "https://verein.example"))

# ------------------------------------------------------------------ HTTP
srv = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
ADMIN = {"X-OAAP-User": "anna", "X-OAAP-Roles": "admin"}


def req(method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    h = dict(headers or {})
    data = None
    if isinstance(body, bytes):
        data = body
    elif body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    c.request(method, path, data, h)
    r = c.getresponse()
    out = r.read()
    return r.status, dict(r.getheaders()), out


st, _, b = req("GET", "/")
check("Platzhalter vor dem ersten Veröffentlichen", st == 200 and b"Hier entsteht" in b)
st, _, b = req("GET", "/gibt-es-nicht/")
check("vor dem ersten Veröffentlichen: andere Pfade 404, nicht der Platzhalter",
      st == 404 and b"Hier entsteht" not in b)
st, _, _ = req("GET", "/edit/")
check("Editor ohne Admin 403", st == 403)
st, _, _ = req("GET", "/edit/", headers={"X-OAAP-User": "bob", "X-OAAP-Roles": "user"})
check("Editor als user 403", st == 403)
st, _, b = req("GET", "/edit/", headers=ADMIN)
check("Editor als admin", st == 200 and b"editor.js" in b)
st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
site = json.loads(b)["site"]
st, _, _ = req("POST", "/edit/api/op", {"op": "add_page", "title": "X"}, ADMIN)
check("ohne X-Webbau 400", st == 400)
W = dict(ADMIN, **{"X-Webbau": "1"})
st, _, _ = req("POST", "/edit/api/op", {"op": "add_page", "title": "X"}, {"X-Webbau": "1"})
check("POST ohne Admin 403", st == 403)
st, _, b = req("POST", "/edit/api/op", {"op": "add_page", "title": "Training", "rev": site["rev"]}, W)
check("Seite anlegen", st == 200 and json.loads(b)["slug"] == "training")
st, _, b = req("POST", "/edit/api/op", {"op": "add_page", "title": "Alt", "rev": site["rev"]}, W)
check("alte Fassung 409", st == 409)
st, _, b = req("POST", "/edit/api/upload", {"large": base64.b64encode(b"<svg onload=alert(1)>").decode(),
                                             "w": 10, "h": 10}, W)
check("SVG abgelehnt", st == 400)
png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
st, _, b = req("POST", "/edit/api/upload", {"large": base64.b64encode(png).decode(), "w": 1, "h": 1}, W)
img = json.loads(b).get("image") or {}
check("PNG angenommen", st == 200 and img.get("src", "").endswith(".png"), b)
st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
site = json.loads(b)["site"]
hero = site["pages"][0]["blocks"][0]
st, _, b = req("POST", "/edit/api/op", {"op": "set_field", "page": "", "block": hero["id"], "path": "image",
                                         "value": dict(img, alt="Halle")}, W)
check("Bild gesetzt", st == 200)
st, _, b = req("GET", "/edit/preview/training/", headers=ADMIN)
check("Vorschau Unterseite", st == 200 and b"data-wb-block" in b)
st, _, b = req("POST", "/edit/api/publish", {}, W)
check("veröffentlicht", st == 200 and json.loads(b)["site"]["published"]["by"] == "anna")
st, h, b = req("GET", "/")
check("Startseite öffentlich", st == 200 and b"canonical" in b and b"data-wb" not in b)
etag = h.get("ETag")
st, _, _ = req("GET", "/", headers={"If-None-Match": etag})
check("304 mit ETag", st == 304)
st, h, _ = req("GET", "/training")
check("ohne Schrägstrich 301", st == 301 and h.get("Location") == "/training/")
st, _, _ = req("GET", "/training/")
check("Unterseite öffentlich", st == 200)
st, h, _ = req("GET", "/img/" + img["src"])
check("Bild öffentlich", st == 200 and h.get("Content-Type") == "image/png" and "immutable" in h.get("Cache-Control", ""))
st, _, _ = req("GET", "/img/../site.json")
check("kein Weg hinaus", st == 404)
st, _, _ = req("GET", "/site.json")
check("Entwurf nicht öffentlich", st == 404)
st, _, b = req("GET", "/sitemap.xml")
check("Sitemap öffentlich", st == 200 and b"https://verein.example/training/" in b)
st, _, b = req("GET", "/robots.txt")
check("robots.txt", st == 200 and b"Sitemap: https://verein.example/sitemap.xml" in b)
st, _, _ = req("HEAD", "/")
check("HEAD", st == 200)
check("Verlauf geschrieben", len(os.listdir(os.path.join(TMP, "history"))) == 1)

# ------------------------------------------------------------------ MCP-Tür
RPC = [0]


def mcp(method, params=None, headers=ADMIN):
    RPC[0] += 1
    st, _, b = req("POST", "/mcp", {"jsonrpc": "2.0", "id": RPC[0], "method": method, "params": params or {}},
                   headers)
    return st, json.loads(b) if b else None


def call(name, args=None, headers=ADMIN):
    st, j = mcp("tools/call", {"name": name, "arguments": args or {}}, headers)
    res = j["result"]
    text = res["content"][0]["text"]
    try:
        return res["isError"], json.loads(text)
    except ValueError:
        return res["isError"], text


st, j = mcp("initialize", {"protocolVersion": "2025-06-18"})
check("MCP initialize", st == 200 and j["result"]["serverInfo"]["name"] == "oaap-webbau")
st, j = mcp("tools/list")
tools = {t["name"]: t for t in j["result"]["tools"]}
check("neun Werkzeuge", set(tools) == {"webbau_events_list", "webbau_status", "webbau_event_add",
                                        "webbau_event_update", "webbau_event_delete", "webbau_publish",
                                        "webbau_voices_list", "webbau_voice_accept", "webbau_voice_reject"}, set(tools))
check("Stimmen-Werkzeuge markiert", tools["webbau_voices_list"]["annotations"]["readOnlyHint"]
      and not tools["webbau_voice_accept"]["annotations"]["readOnlyHint"]
      and not tools["webbau_voice_accept"]["annotations"].get("destructiveHint")
      and tools["webbau_voice_reject"]["annotations"]["destructiveHint"])
check("lesend markiert", tools["webbau_events_list"]["annotations"]["readOnlyHint"]
      and not tools["webbau_event_add"]["annotations"]["readOnlyHint"]
      and tools["webbau_event_delete"]["annotations"]["destructiveHint"])
st, j = mcp("tools/list")
check("Beschreibungen fest", {t["name"]: t["description"] for t in j["result"]["tools"]}
      == {n: t["description"] for n, t in tools.items()})
err, r = call("webbau_events_list", headers={"X-OAAP-User": "bob", "X-OAAP-Roles": "user"})
check("MCP nur admin", err and "Administration" in r)
err, r = call("webbau_events_list")
check("Liste", not err and len(r["blocks"]) == 1 and r["blocks"][0]["events"] == [], r)
blk = r["blocks"][0]["block"]
err, r = call("webbau_event_add", {"date": "20.12.2026", "title": "X"})
check("Datum falsch abgelehnt", err)
err, r = call("webbau_event_add", {"date": "2026-02-30", "title": "X"})
check("Datum unmöglich abgelehnt", err)
err, r = call("webbau_event_add", {"date": "2099-12-20", "time": "18:00", "title": "Weihnachtsturnier",
                                   "place": "Halle Süd"})
check("Termin eingetragen", not err and r["index"] == 0 and r["status"]["unpublished_changes"], r)
err, r = call("webbau_event_add", {"date": "2099-01-05", "title": "Neujahrsempfang"})
check("zweiter Termin angehängt", not err and r["index"] == 1, r)
err, r = call("webbau_event_add", {"date": "2000-01-01", "title": "Alt"})
check("Vergangenheit warnt", not err and "warning" in r)
err, r = call("webbau_events_list")
ev = r["blocks"][0]["events"]
check("nach Datum sortiert", [e["title"] for e in ev] == ["Alt", "Neujahrsempfang", "Weihnachtsturnier"]
      and ev[0]["past"], ev)
err, r = call("webbau_event_update", {"block": blk, "index": 1, "title_was": "Falsch", "place": "Aula"})
check("falscher title_was abgelehnt", err and "Neujahrsempfang" in r)
err, r = call("webbau_event_update", {"block": blk, "index": 1, "title_was": "Neujahrsempfang", "place": "Aula",
                                      "time": "11 Uhr"})
check("Termin geändert", not err and r["event"]["place"] == "Aula" and r["event"]["title"] == "Neujahrsempfang", r)
err, r = call("webbau_event_update", {"block": blk, "index": 1, "title_was": "Neujahrsempfang", "title": " "})
check("leerer Titel abgelehnt", err)
err, r = call("webbau_event_delete", {"block": blk, "index": 2, "title_was": "Alt"})
check("Löschen nur mit passendem Titel", not err, r)
err, r = call("webbau_events_list")
check("gelöscht", [e["title"] for e in r["blocks"][0]["events"]] == ["Neujahrsempfang", "Weihnachtsturnier"])
st, _, b = req("GET", "/")
check("Entwurf noch nicht öffentlich", b"Weihnachtsturnier" not in b)
err, r = call("webbau_publish", headers=dict(ADMIN, **{"X-OAAP-User": "chat-anna"}))
check("über MCP veröffentlicht", not err and not r["status"]["unpublished_changes"], r)
err, r = call("webbau_publish")
check("zweimal: nichts zu tun", not err and "Nichts zu tun" in r["done"])
st, _, b = req("GET", "/")
check("Termin öffentlich", b"Weihnachtsturnier" in b and b'"startDate": "2099-12-20T18:00"' in b)
err, r = call("webbau_status")
check("Status", not err and r["published_at"] and any("Impressum" in x for x in r["red_checks"]), r)
st, j = mcp("prompts/get", {"name": "termine", "arguments": {"wunsch": "Training dienstags"}})
check("Prompt", "Training dienstags" in j["result"]["messages"][0]["content"]["text"])
st, _, _ = req("GET", "/mcp")
check("GET /mcp 405", st == 405)

# ------------------------------------------------------------ Kontaktformular
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
from urllib.parse import urlencode  # noqa: E402

FAKE = {"cases": [], "down": False, "seen_auth": set()}


class FakeCases(BaseHTTPRequestHandler):
    """Die Tür /platform/cases/submit, wie vorgaenge sie anbietet."""

    def log_message(self, *a):
        pass

    def reply(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        FAKE["seen_auth"].add(self.headers.get("Authorization"))
        if FAKE["down"]:
            return self.reply(502, {})
        self.reply(200, {"default": "eingang", "queues": [{"id": "eingang", "title": "Eingang"},
                                                          {"id": "vorstand", "title": "Vorstand"}]})

    def do_POST(self):
        FAKE["seen_auth"].add(self.headers.get("Authorization"))
        if FAKE["down"]:
            return self.reply(502, {})
        doc = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FAKE["cases"].append(doc)
        self.reply(201, {"ok": True, "number": len(FAKE["cases"]), "id": "x"})


fsrv = ThreadingHTTPServer(("127.0.0.1", 0), FakeCases)
threading.Thread(target=fsrv.serve_forever, daemon=True).start()
app.CASES = forms.Cases(f"http://127.0.0.1:{fsrv.server_address[1]}/platform/cases/submit", "k-test",
                        os.path.join(TMP, "outbox"))
FORM_CT = {"Content-Type": "application/x-www-form-urlencoded"}

# Modell und Renderer
check("Formular im Modell", "form" in model.BLOCKS and model.new_block("form")["queue"] == ""
      and model.new_block("form")["title"] == "Schreiben Sie uns")
check("Eingang geprüft", raises(model.clean_queue, "Vorstand!") and model.clean_queue("vorstand") == "vorstand")
fs = model.apply(model.empty_site("TV F"), {"op": "add_block", "page": "", "type": "form"})
fb = fs["pages"][0]["blocks"][-1]
pub = render.render_page(fs, fs["pages"][0], render.Ctx(edit=False))
check("leeres Formular erscheint trotzdem", 'action="/_form/send"' in pub and 'name="website"' in pub
      and f'value="{fb["id"]}"' in pub and "<script src" not in pub)
check("Datenschutz verlinkt", 'href="/datenschutz/">Datenschutz</a>' in pub)
ed = render.render_page(fs, fs["pages"][0], render.Ctx(edit=True, base="/edit/preview/",
                        cases={"ok": True, "default": "eingang", "queues": {"eingang": "Eingang", "vorstand": "Vorstand"}}))
check("Editor: kein echtes Formular", "<form" not in ed.split("<main>")[1] and 'data-wb-queue="queue"' in ed
      and ">Vorstand</option>" in ed)
ed = render.render_page(fs, fs["pages"][0], render.Ctx(edit=True, cases={"ok": False, "why": "Fehlt."}))
check("Editor: Warnung ohne Vorgänge", "wb-edit-warn" in ed and "Fehlt." in ed)
ck = render.checks(fs, fs["pages"][0], "https://x", {"ok": False})
check("Ampel rot ohne Vorgänge", any(l == "err" and "Formular" in t for l, t in ck))
fs2 = model.apply(fs, {"op": "set_field", "page": "", "block": fb["id"], "path": "queue", "value": "weg"})
ck = render.checks(fs2, fs2["pages"][0], "https://x", {"ok": True, "queues": {"eingang": "E"}})
check("Ampel: Eingang fehlt", any(l == "warn" and "weg" in t for l, t in ck))
old_dse = model.apply(fs, {"op": "set_field", "page": "datenschutz",
                           "block": fs["pages"][2]["blocks"][0]["id"], "path": "text", "value": "Keine Cookies."})
check("Ampel: Datenschutz nennt Formular nicht",
      any("Datenschutzerklärung" in t for _, t in render.checks(old_dse, old_dse["pages"][2], "https://x")))
check("neue Vorlage nennt Formular",
      not any("Datenschutzerklärung" in t for _, t in render.checks(fs, fs["pages"][2], "https://x")))

# Ende zu Ende: Formular in den Entwurf, noch nicht veröffentlicht
st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
site = json.loads(b)["site"]
st, _, b = req("POST", "/edit/api/op", {"op": "add_block", "page": "training", "type": "form", "rev": site["rev"]}, W)
fid = json.loads(b)["new_block"]
req("POST", "/edit/api/op", {"op": "set_field", "page": "training", "block": fid, "path": "queue",
                             "value": "vorstand"}, W)
req("POST", "/edit/api/op", {"op": "set_field", "page": "training", "block": fid, "path": "thanks",
                             "value": "Danke, bis zum Training!"}, W)
st, _, b = req("GET", "/edit/preview/training/", headers=ADMIN)
check("Vorschau zeigt Eingänge", b'<option value="vorstand" selected>Vorstand</option>' in b)
check("Schlüssel geht mit", FAKE["seen_auth"] == {"Bearer k-test"}, FAKE["seen_auth"])
st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
check("Ampel grün mit Vorgängen", any("werden Vorgänge" in t for _, t in json.loads(b)["checks"]["training"]))

GOOD = {"p": "training", "b": fid, "website": "", "name": "Max  Muster", "email": "max@example.org",
        "phone": "0170 1", "message": "Darf ich mal\nmittrainieren?", "consent": "1"}


def send(fields, headers=None):
    return req("POST", "/_form/send", urlencode(fields).encode(), dict(FORM_CT, **(headers or {})))


st, _, b = send(GOOD)
check("vor dem Veröffentlichen unbekannt", st == 400 and "gibt es nicht mehr" in b.decode())
req("POST", "/edit/api/publish", {}, W)
st, _, b = req("GET", "/training/")
check("Formular veröffentlicht", b'action="/_form/send"' in b and fid.encode() in b)
st, h, _ = send(GOOD)
check("angenommen → 303 Danke", st == 303 and h.get("Location") == f"/_form/danke?p=training&b={fid}", (st, h))
c = FAKE["cases"][-1] if FAKE["cases"] else {}
check("Vorgang angelegt", len(FAKE["cases"]) == 1 and c["kind"] == "question" and c["queue"] == "vorstand"
      and c["title"] == "Kontakt über die Webseite: Max Muster" and "max@example.org" in c["body"]
      and "mittrainieren?" in c["body"] and c["object"] == {"kind": "webbau.form", "id": f"training/{fid}"}, c)
st, _, b = req("GET", h["Location"])
check("Danke-Seite", st == 200 and "Danke, bis zum Training!".encode() in b and b"noindex" in b
      and b'href="/training/"' in b)
st, _, b = send(dict(GOOD, website="http://spam"))
check("Köder: still verworfen", st == 303 and len(FAKE["cases"]) == 1)
st, _, b = send(dict(GOOD, email="kein-at"))
check("E-Mail geprüft", st == 400 and "E-Mail" in b.decode() and len(FAKE["cases"]) == 1)
st, _, b = send(dict(GOOD, consent=""))
check("Zustimmung nötig", st == 400)
st, _, b = send(dict(GOOD, message="http://a http://b http://c www.d"))
check("zu viele Links", st == 400 and "Links" in b.decode())
st, _, b = send(dict(GOOD, b="00000000"))
check("fremder Baustein", st == 400)
st, _, b = req("POST", "/_form/send", json.dumps(GOOD).encode(), {"Content-Type": "application/json"})
check("nur Formular-Kodierung", st == 400)
st, _, b = send(dict(GOOD, message="x" * 6000))
check("zu lang", st == 400)

# Vorgänge weg: die Nachricht wartet und wird nachgereicht
FAKE["down"] = True
st, _, _ = send(dict(GOOD, name="Erika", email="e@example.org"), {"X-Forwarded-For": "10.0.0.2"})
check("ohne Vorgänge trotzdem Danke", st == 303 and app.CASES.waiting() == 1)
app.CASES._info["at"] = 0
st, _, b = req("GET", "/edit/preview/training/", headers=ADMIN)
check("Editor sagt: wartet", "1 Meldung(en) warten".encode() in b)
check("nachreichen scheitert leise", app.CASES.flush() == 0 and app.CASES.waiting() == 1)
FAKE["down"] = False
check("nachgereicht", app.CASES.flush() == 1 and app.CASES.waiting() == 0
      and FAKE["cases"][-1]["title"].endswith("Erika"))

# Bremse je Absender
for i in range(forms.PER_SENDER[0]):
    send(dict(GOOD, name=f"Flut {i}"), {"X-Forwarded-For": "10.0.0.9"})
st, _, b = send(dict(GOOD, name="Flut 5"), {"X-Forwarded-For": "10.0.0.9"})
check("sechste je Absender gebremst", st == 429 and "Minuten" in b.decode())
st, _, _ = send(dict(GOOD, name="Andere"), {"X-Forwarded-For": "10.0.0.10"})
check("anderer Absender geht", st == 303)
lim = forms.Limiter()
for i in range(forms.OVERALL[0]):
    lim.hit(f"s{i}", now=1000 + i)
try:
    lim.hit("neu", now=1100)
    check("Bremse gesamt", False)
except forms.Busy:
    check("Bremse gesamt", True)

# ohne Schlüssel: Ausgang statt Fehler
nok = forms.Cases("", "", os.path.join(TMP, "outbox2"))
check("ohne Schlüssel: nicht ok", not nok.info()["ok"] and "Vorgänge" in nok.info()["why"])
check("ohne Schlüssel: parkt", nok.submit({"kind": "question", "title": "t", "body": "b"}) is False
      and nok.waiting() == 1)

# ------------------------------------------------------- Rückgängig + Fassungen
from webbau import undo  # noqa: E402

h = undo.History(os.path.join(TMP, "u-test.json"))
a = model.empty_site("A")
b_ = model.apply(a, {"op": "set_field", "page": "", "block": a["pages"][0]["blocks"][0]["id"], "path": "title",
                     "value": "A1"})
c_ = model.apply(b_, {"op": "set_field", "page": "", "block": a["pages"][0]["blocks"][0]["id"], "path": "title",
                      "value": "A12"})
h.record(a, b_, "k", "Text", now=100)
h.record(b_, c_, "k", "Text", now=105)
check("Tippen = ein Schritt", h.counts()["undo"] == 1)
h.record(c_, c_, "x", "nichts", now=106)
check("ohne Änderung kein Schritt", h.counts()["undo"] == 1)
back = h.step(dict(c_, published={"rev": 1}), back=True)
check("Rückgängig bringt Inhalt", back["pages"][0]["blocks"][0]["title"] == "A" and back["rev"] == c_["rev"] + 1
      and back["published"] == {"rev": 1})
fwd = h.step(back, back=False)
check("Wiederholen", fwd["pages"][0]["blocks"][0]["title"] == "A12" and h.counts() ["redo"] == 0)
h.record(c_, a, "k", "Text", now=200)
check("nach 20 s neuer Schritt", h.counts()["undo"] == 2)
check("Stapel überlebt Neustart", undo.History(os.path.join(TMP, "u-test.json")).counts()["undo"] == 2)

st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
j = json.loads(b)
site, hist0 = j["site"], j["history"]
check("Verlauf in der Antwort", hist0["undo"] >= 1, hist0)
home = site["pages"][0]
n0 = len(home["blocks"])
victim = home["blocks"][1]
st, _, b = req("POST", "/edit/api/op", {"op": "delete_block", "page": "", "block": victim["id"], "rev": site["rev"]}, W)
j = json.loads(b)
check("Baustein weg", len(j["site"]["pages"][0]["blocks"]) == n0 - 1
      and j["history"]["undo_label"] == "Baustein entfernt", j.get("history"))
st, _, b = req("POST", "/edit/api/undo", {}, W)
j = json.loads(b)
check("Rückgängig holt Baustein", st == 200 and [x["id"] for x in j["site"]["pages"][0]["blocks"]].count(victim["id"]) == 1
      and j["history"]["redo"] == 1)
st, _, b = req("POST", "/edit/api/redo", {}, W)
check("Wiederholen löscht wieder", victim["id"] not in [x["id"] for x in json.loads(b)["site"]["pages"][0]["blocks"]])
req("POST", "/edit/api/undo", {}, W)
st, _, b = req("POST", "/edit/api/undo", {}, headers=ADMIN)
check("Rückgängig nur mit Editor-Kennung", st == 400)
st, _, b = req("POST", "/edit/api/undo", {}, {"X-OAAP-User": "bob", "X-OAAP-Roles": "user", "X-Webbau": "1"})
check("Rückgängig nur admin", st == 403)
# Chat-Änderung ist rückgängig zu machen
err, r = call("webbau_event_add", {"date": "2099-03-01", "title": "Aus dem Chat"})
st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
check("Chat-Änderung im Verlauf", json.loads(b)["history"]["undo_label"] == "im Chat geändert")
st, _, b = req("POST", "/edit/api/undo", {}, W)
check("Chat-Termin rückgängig", b"Aus dem Chat" not in b)
# alles zurück bis zum Anfang, dann 409
for _ in range(200):
    st, _, b = req("POST", "/edit/api/undo", {}, W)
    if st != 200:
        break
check("am Anfang 409", st == 409 and "Nichts mehr" in json.loads(b)["error"])

# Fassungen
st, _, b = req("GET", "/edit/api/versions", headers=ADMIN)
vs = json.loads(b)["versions"]
check("Fassungen gelistet", len(vs) >= 3 and vs[0].get("live") and not vs[1].get("live"), vs[:2])
check("neue Fassung nennt Veröffentlicher", vs[0]["by"] in ("anna", "chat-anna"), vs[0])
check("Reihenfolge mit Nummer", sorted(["20261212-223414.json", "20261212-223414-2.json", "20261212-223413.json"],
                                       key=app.hkey) == ["20261212-223413.json", "20261212-223414.json",
                                                          "20261212-223414-2.json"])
first = vs[-1]
st, _, b = req("GET", "/edit/api/versions")
check("Fassungen nur admin", st == 403)
st, _, b = req("POST", "/edit/api/restore", {"id": "../site"}, W)
check("Fassung: kein Weg hinaus", st == 400)
st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
before = json.loads(b)["site"]
st, _, b = req("POST", "/edit/api/restore", {"id": first["id"]}, W)
j = json.loads(b)
check("Fassung geholt", st == 200 and [p_["title"] for p_ in j["site"]["pages"]] == first["pages"]
      and j["site"]["published"] == before["published"] and "zurückgeholt" in j["history"]["undo_label"], j.get("history"))
st, _, b = req("GET", "/")
check("Holen ändert die öffentliche Seite nicht", b"Weihnachtsturnier" in b)
st, _, b = req("POST", "/edit/api/undo", {}, W)
check("Holen ist rückgängig zu machen", [p_["title"] for p_ in json.loads(b)["site"]["pages"]]
      == [p_["title"] for p_ in before["pages"]])

# ------------------------------------------------- Schnellstart, Stile, Bausteine (0.5.0)
from webbau import templates  # noqa: E402

pub = render.Ctx(edit=False, site_url="https://verein.example", today=TODAY)
ed = render.Ctx(edit=True, base="/edit/preview/", media="/edit/media/", assets="/edit/static/", today=TODAY)
for t in templates.THEMES:
    for st_ in model.STYLES:
        v = templates.build(t, st_, "TV Muster", "Musterstadt", today=TODAY)
        hs = [render.render_page(v, pg, pub) for pg in v["pages"]]
        check(f"Vorlage {t}/{st_}: je Seite eine h1", all(x.count("<h1") == 1 for x in hs))
        check(f"Vorlage {t}/{st_}: kein data-wb", not any("data-wb" in x for x in hs))
        check(f"Vorlage {t}/{st_}: Beschreibungen", all(70 <= len(pg["description"]) <= 160
                                                         for pg in v["pages"] if pg["slug"] not in model.LEGAL),
              [(pg["slug"], len(pg["description"])) for pg in v["pages"]])
        check(f"Vorlage {t}/{st_}: Stil und Kopf", v["design"]["style"] == st_ and all(
            b["variant"] == model.STYLES[st_]["hero"] for pg in v["pages"] for b in pg["blocks"] if b["type"] == "hero"))
        check(f"Vorlage {t}/{st_}: Impressum, Datenschutz", [pg["slug"] for pg in v["pages"]][-2:] == list(model.LEGAL))
        check(f"Vorlage {t}/{st_}: Stil-CSS", (render.STYLE_CSS.get(st_, "")[:40] in hs[0]))
v = templates.build("verein", "klar", "TV Muster", "Musterstadt", today=TODAY)
check("Vorlage: Thema-Farben", v["design"]["primary"] == templates.preset("verein")[1])
check("Vorlage: Ort im Text", "in Musterstadt" in json.dumps(v, ensure_ascii=False))
check("Vorlage ohne Ort", "bei Ihnen vor Ort" in json.dumps(templates.build("gastro", "warm", "Zur Linde"),
                                                            ensure_ascii=False))
check("Vorlage: Termine in der Zukunft", all(model.DATE_RE.match(it["date"]) and it["date"] > TODAY.isoformat()
                                              for b in v["pages"][0]["blocks"] if b["type"] == "events" for it in b["items"]))
check("Vorlage: unbekanntes Thema", raises(templates.build, "casino", "klar", "X"))
check("Vorlage: unbekannter Stil", raises(templates.build, "verein", "neon", "X"))
check("Vorlage: Name nötig", raises(templates.build, "verein", "klar", "  "))
check("Vorlage: Farbe geprüft", raises(templates.build, "verein", "klar", "X", "", "red"))
check("Vorlage: Name escaped", "<script>x</script>" not in render.render_page(
    templates.build("verein", "klar", "<script>x</script>"), templates.build("verein", "klar", "<script>x</script>")["pages"][0], pub))
hv = render.render_page(v, v["pages"][0], pub)
check("Organisation als Sportverein", '"@type": "SportsOrganization"' in hv)
mp = next(pg for pg in v["pages"] if pg["slug"] == "mitmachen")
hm = render.render_page(v, mp, pub)
check("FAQ als details", hm.count("<details") == 3 and '"@type": "FAQPage"' in hm)
check("Preise als Liste mit Haken", "wb-prices-cards" in hm and "<li>Alle Gruppen</li>" in hm)
check("Ampel: Beispielangaben", any("Beispielangaben" in m for _, m in render.checks(v, v["pages"][0], "x")))
check("Ampel: Formular-Seite ohne Beispiel", not any("Beispielangaben" in m for _, m in render.checks(v, mp, "x")))
check("Neuigkeiten: neueste zuerst", hv.index("Neue Trainingszeiten") < hv.index("Rückblick"))
check("Neuigkeiten: Datum lang", "Dezember 2026" in hv or "November 2026" in hv)

# neue Bausteine: leer unsichtbar, Ansicht und Hintergrund geprüft
e = model.empty_site("X")
for t in ("features", "gallery", "faq", "pricing", "hours", "stats", "quotes", "news"):
    e = model.apply(e, {"op": "add_block", "page": "", "type": t})
he = render.render_page(e, e["pages"][0], pub)
check("leere neue Bausteine erscheinen nicht", not any(f'class="wb-b wb-b-{t}' in he for t in
                                                         ("features", "gallery", "faq", "pricing", "hours", "stats",
                                                          "quotes", "news")))
hed = render.render_page(e, e["pages"][0], ed)
g = model.apply(e, {"op": "set_field", "page": "", "block": next(b["id"] for b in e["pages"][0]["blocks"]
                                                               if b["type"] == "gallery"), "path": "title", "value": "Fotos"})
check("Galerie ohne Foto erscheint nicht", 'class="wb-b wb-b-gallery' not in render.render_page(g, g["pages"][0], pub))
check("neue Bausteine im Editor", all(f'data-wb-type="{t}"' in hed for t in ("features", "gallery", "news")))
check("Ansicht im Editor angeboten", "data-wb-opts=" in hed and "&quot;variant&quot;" in hed)
fb = next(b for b in e["pages"][0]["blocks"] if b["type"] == "features")
e2 = model.apply(e, {"op": "set_field", "page": "", "block": fb["id"], "path": "variant", "value": "list"})
e2 = model.apply(e2, {"op": "set_field", "page": "", "block": fb["id"], "path": "bg", "value": "dark"})
e2 = model.apply(e2, {"op": "set_field", "page": "", "block": fb["id"], "path": "items.0.title", "value": "Kurse"})
h2 = render.render_page(e2, e2["pages"][0], pub)
check("Ansicht und Hintergrund", "wb-feats-list" in h2 and "wb-b-features wb-bg-dark" in h2)
check("Ansicht geprüft", raises(model.apply, e, {"op": "set_field", "page": "", "block": fb["id"], "path": "variant",
                                                 "value": "<x>"}))
check("Hintergrund geprüft", raises(model.apply, e, {"op": "set_field", "page": "", "block": fb["id"], "path": "bg",
                                                     "value": "red"}))
hero_id = e["pages"][0]["blocks"][0]["id"]
check("Kopf ohne Hintergrund", raises(model.apply, e, {"op": "set_field", "page": "", "block": hero_id, "path": "bg",
                                                      "value": "soft"}))
e3 = model.apply(e, {"op": "set_field", "page": "", "block": hero_id, "path": "variant", "value": "split"})
check("Kopf geteilt ohne Bild mit Muster", "wb-hs-deco" in render.render_page(e3, e3["pages"][0], pub))
check("Stil setzt Schrift", model.apply(e, {"op": "set_design", "style": "elegant"})["design"]["font"] == "klassisch")
check("Stil geprüft", raises(model.apply, e, {"op": "set_design", "style": "x"}))
old = {"id": "a", "type": "hero", "title": "Alt", "text": "", "button_text": "", "button_link": "", "image": None}
check("alter Baustein ohne Ansicht", model.variant(old) == "full")

# Schnellstart über HTTP
st, _, b = req("GET", "/edit/template-preview?theme=handwerk&style=kraeftig&name=Meier&place=Ort", headers=ADMIN)
check("Vorlagen-Vorschau", st == 200 and b"Meier" in b and b"noindex" in b and b"data-wb" not in b)
st, _, b = req("GET", "/edit/template-preview?theme=handwerk&style=kraeftig")
check("Vorlagen-Vorschau nur admin", st == 403)
st, _, b = req("GET", "/edit/template-preview?theme=nix&style=klar", headers=ADMIN)
check("Vorlagen-Vorschau prüft", st == 400)
st, _, b = req("GET", "/edit/", headers=ADMIN)
check("Editor kennt Vorlagen", b'"themes"' in b and b'"fresh": false' in b)
st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
before = json.loads(b)["site"]
st, _, b = req("POST", "/edit/api/start", {"theme": "praxis", "style": "elegant", "name": "Praxis Dr. Muster",
                                            "place": "Musterstadt", "logo": {"src": "0123456789abcdef.png", "w": 1,
                                                                             "h": 1}}, W)
check("Start: fremdes Logo abgelehnt", st == 400)
st, _, b = req("POST", "/edit/api/start", {"theme": "praxis", "style": "elegant", "name": "Praxis Dr. Muster",
                                            "place": "Musterstadt", "logo": img}, W)
j = json.loads(b)
check("Start: Vorlage übernommen", st == 200 and j["site"]["design"]["style"] == "elegant"
      and j["site"]["design"]["logo"]["src"] == img["src"] and j["site"]["published"] == before["published"]
      and "Vorlage" in j["history"]["undo_label"], j.get("history"))
check("Start: Seiten der Praxis", [p_["slug"] for p_ in j["site"]["pages"]] == ["", "team", "leistungen", "kontakt",
                                                                               "impressum", "datenschutz"])
st, _, b = req("GET", "/")
check("Start ändert die öffentliche Seite nicht", b"Praxis Dr. Muster" not in b)
st, _, b = req("POST", "/edit/api/start", {"theme": "praxis", "style": "elegant", "name": "X"}, {"X-Webbau": "1"})
check("Start nur admin", st == 403)
st, _, b = req("POST", "/edit/api/undo", {}, W)
check("Start ist rückgängig zu machen", [p_["title"] for p_ in json.loads(b)["site"]["pages"]]
      == [p_["title"] for p_ in before["pages"]])
check("frische Seite", app.fresh(model.empty_site()) and not app.fresh(before))

# ------------------------------------------------------- Sichtbarkeit (0.6.0)
from webbau import indexnow, undo  # noqa: E402
v0 = model.empty_site("TV Sicht")
check("Sichtbarkeit: Vorgaben", model.vis(v0) == model.VISIBILITY and model.vis({"design": {}}) == model.VISIBILITY)
check("Sichtbarkeit: unbekannte KI-Einstellung", raises(model.apply, v0, {"op": "set_visibility", "ai": "egal"}))
vg = model.apply(v0, {"op": "set_visibility", "verify_google": '<meta name="google-site-verification" '
                                                               'content="abcDEF_123-xyz" />'})
check("Bestätigungscode aus Schnipsel", model.vis(vg)["verify_google"] == "abcDEF_123-xyz")
check("Bestätigungscode geprüft", raises(model.apply, v0, {"op": "set_visibility", "verify_bing": "a\"><script>"}))
vk = model.apply(v0, {"op": "set_visibility", "indexnow": True})
key = model.vis(vk)["indexnow_key"]
check("IndexNow-Schlüssel", len(key) == 32 and all(c in "0123456789abcdef" for c in key))
vk2 = model.apply(model.apply(vk, {"op": "set_visibility", "indexnow": False}), {"op": "set_visibility",
                                                                                 "indexnow": True})
check("Schlüssel bleibt beim Aus- und Einschalten", model.vis(vk2)["indexnow_key"] == key)
check("llms.txt reserviert", raises(model.apply, model.apply(v0, {"op": "add_page", "title": "Z"}),
                                   {"op": "set_page", "page": "z", "slug": "llms.txt"}))

r_yes = render.robots_txt(v0, "https://verein.example")
check("robots: Vorgabe offen", "GPTBot" not in r_yes and "Sitemap: https://verein.example/sitemap.xml" in r_yes
      and "Disallow: /edit/" in r_yes)
va = model.apply(v0, {"op": "set_visibility", "ai": "answers"})
r_ans = render.robots_txt(va, "")
check("robots: nur Antworten", "User-agent: GPTBot" in r_ans and "User-agent: ClaudeBot" in r_ans
      and "OAI-SearchBot" not in r_ans and "Claude-User" not in r_ans and "Sitemap" not in r_ans)
vn = model.apply(v0, {"op": "set_visibility", "ai": "no"})
r_no = render.robots_txt(vn, "")
check("robots: KI nein", "User-agent: OAI-SearchBot" in r_no and "User-agent: GPTBot" in r_no
      and r_no.index("Disallow: /\n") < r_no.index("User-agent: *"))
vs = model.apply(v0, {"op": "set_visibility", "search": False})
check("robots: Baustelle", render.robots_txt(vs, "x").endswith("User-agent: *\nDisallow: /\n"))
check("robots: nie veröffentlicht", "Allow: /" in render.robots_txt(None, ""))

ls = model.empty_site("TV [Sicht]")
ls["pages"][0]["description"] = "Handball in\nMusterstadt"
cb = next(b for b in ls["pages"][0]["blocks"] if b["type"] == "contact")
cb.update(address="Am Platz 1\n12345 Musterstadt", email="info@tv.example", phone="0123 456", hours="Di 18 Uhr")
eb = next(b for b in ls["pages"][0]["blocks"] if b["type"] == "events")
eb["items"] = [{"date": (TODAY + datetime.timedelta(days=3)).isoformat(), "time": "18:00", "title": "Heimspiel",
                "place": "Halle"},
               {"date": (TODAY - datetime.timedelta(days=3)).isoformat(), "time": "", "title": "Vorbei", "place": ""}]
lt = render.llms_txt(ls, "https://verein.example/", TODAY)
check("llms.txt: Kopf", lt.startswith("# TV (Sicht)\n\n> Handball in Musterstadt\n"), lt[:80])
check("llms.txt: Seiten mit Adresse", "- [Startseite](https://verein.example/)" in lt
      and "## Optional\n- [Impressum](https://verein.example/impressum/)" in lt)
check("llms.txt: nur kommende Termine", "Heimspiel (18:00, Halle)" in lt and "Vorbei" not in lt)
check("llms.txt: Kontakt", "- Adresse: Am Platz 1, 12345 Musterstadt" in lt and "- E-Mail: info@tv.example" in lt)
check("llms.txt: aus bei KI nein", render.llms_txt(model.apply(ls, {"op": "set_visibility", "ai": "no"}), "") == "")
check("llms.txt: aus bei Baustelle", render.llms_txt(model.apply(ls, {"op": "set_visibility", "search": False}),
                                                     "") == "")

h0 = render.render_page(v0, v0["pages"][0], pub)
check("Kopf: kein noindex", 'content="noindex"' not in h0 and 'twitter:card" content="summary"' in h0)
check("Kopf: noindex auf Baustelle", 'content="noindex"' in render.render_page(vs, vs["pages"][1], pub))
check("Prüfung: Baustelle", any("ausgesperrt" in m for _, m in render.checks(vs, vs["pages"][1], "x")))
check("Prüfung: kein Teilbild", any("geteilte Links" in m for _, m in render.checks(v0, v0["pages"][0], "x")))
shimg = {"src": "0123456789abcdef.jpg", "src_small": "0123456789abcdef-s.jpg", "w": 1200, "h": 630, "alt": "TV"}
vi = model.apply(vg, {"op": "set_visibility", "share_image": shimg})
hi = render.render_page(vi, vi["pages"][0], pub)
check("Kopf: Teilbild", 'og:image" content="https://verein.example/img/0123456789abcdef.jpg"' in hi
      and 'og:image:width" content="1200"' in hi and 'summary_large_image' in hi and 'og:image:alt' in hi)
check("Kopf: Bestätigung nur Startseite", 'google-site-verification" content="abcDEF_123-xyz"' in hi
      and "google-site-verification" not in render.render_page(vi, vi["pages"][1], pub))
check("Kopf: Teilbild auf Unterseite", "0123456789abcdef.jpg" in render.render_page(vi, vi["pages"][1], pub))
check("Teilbild wird veröffentlicht", "0123456789abcdef-s.jpg" in model.images_in(vi))
check("Kopf: im Editor nichts davon", "og:image" not in render.render_page(vi, vi["pages"][0], ed))
check("Prüfung: Teilbild da", not any("geteilte Links" in m for _, m in render.checks(vi, vi["pages"][0], "x")))
lg = model.apply(v0, {"op": "set_design", "logo": dict(shimg, w=200, h=200)})
check("Teilbild: sonst Logo", render.share_image(lg, lg["pages"][1])["w"] == 200
      and 'twitter:card" content="summary"' in render.render_page(lg, lg["pages"][1], pub))

# Rückgängig kennt die Sichtbarkeit, alte Stände lassen sie stehen
check("Rückgängig: Inhalt mit Sichtbarkeit", undo.content(va)["visibility"]["ai"] == "answers")
pre = dict(v0); pre.pop("visibility")                       # eine Seite von vor 0.6.0
h_ = undo.History(os.path.join(TMP, "u-vis.json"))
after = model.apply(pre, {"op": "set_visibility", "ai": "no"})
h_.record(pre, after, "k", "Sichtbarkeit geändert")
back = h_.step(after)
check("Rückgängig: erste Sichtbarkeit an alter Seite", model.vis(back)["ai"] == "yes" and back["visibility"] is None)
check("Rückgängig: alter Stand ohne Sichtbarkeit", undo.with_content(va, {"pages": v0["pages"],
                                                                         "design": v0["design"]})["visibility"]["ai"]
      == "answers")

# IndexNow gegen eine falsche Gegenstelle
PINGS = []


class FakeIndexNow(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        PINGS.append(json.loads(self.rfile.read(n)))
        code = 403 if PINGS[-1]["key"] == "f" * 32 else 202
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()


isrv = ThreadingHTTPServer(("127.0.0.1", 0), FakeIndexNow)
threading.Thread(target=isrv.serve_forever, daemon=True).start()
app.PINGER = indexnow.Pinger(os.path.join(TMP, "indexnow.json"), f"http://127.0.0.1:{isrv.server_address[1]}/indexnow")
st_ = app.PINGER.send("https://verein.example", "f" * 32, ["https://verein.example/"])
check("IndexNow: 403 erklärt", not st_["ok"] and "Schlüssel" in st_["says"])
dead = indexnow.Pinger(os.path.join(TMP, "dead.json"), "http://127.0.0.1:9/x").send("https://a.example", "k", ["u"])
check("IndexNow: nicht erreichbar", dead["code"] == 0 and not dead["ok"])
check("IndexNow: nie ohne https", app.PINGER.later("http://verein.example", "k", ["u"]) is None
      and app.PINGER.later("https://verein.example", "k", []) is None)

# über HTTP: einstellen, veröffentlichen, ausliefern, melden
st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
cur = json.loads(b)["site"]
st, _, b = req("POST", "/edit/api/op", {"op": "set_visibility", "ai": "answers", "indexnow": True}, W)
j = json.loads(b)
k2 = j["site"]["visibility"]["indexnow_key"]
check("HTTP: Sichtbarkeit setzen", st == 200 and j["site"]["visibility"]["ai"] == "answers"
      and j["history"]["undo_label"] == "Sichtbarkeit geändert")
st, _, b = req("POST", "/edit/api/op", {"op": "set_visibility", "ai": "no"}, {"X-Webbau": "1"})
check("HTTP: Sichtbarkeit nur admin", st == 403)
st, _, b = req("GET", "/robots.txt")
check("robots vor dem Veröffentlichen unverändert", b"GPTBot" not in b)
PINGS.clear()
st, _, b = req("POST", "/edit/api/publish", {}, W)
check("HTTP: veröffentlicht", st == 200)
for _ in range(50):
    if PINGS:
        break
    threading.Event().wait(0.05)
check("IndexNow: alle Adressen beim ersten Mal", PINGS and PINGS[-1]["key"] == k2
      and PINGS[-1]["host"] == "verein.example" and "https://verein.example/" in PINGS[-1]["urlList"]
      and PINGS[-1]["keyLocation"] == f"https://verein.example/{k2}.txt", PINGS[-1:] if PINGS else "keine")
first_n = len(PINGS[-1]["urlList"]) if PINGS else 0
st, _, b = req("GET", "/robots.txt")
check("robots nach dem Veröffentlichen", st == 200 and b"User-agent: GPTBot" in b and b"OAI-SearchBot" not in b)
st, h, b = req("GET", f"/{k2}.txt")
check("Schlüsseldatei", st == 200 and b.decode() == k2 and h.get("Content-Type", "").startswith("text/plain"))
st, _, _ = req("GET", "/" + "0" * 32 + ".txt")
check("fremde Schlüsseldatei 404", st == 404)
st, h, b = req("GET", "/llms.txt")
check("llms.txt ausgeliefert", st == 200 and b.startswith(b"# ") and "Seiten" in b.decode())
st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
for _ in range(50):
    # erst das neue Ergebnis zählt (vorher steht noch das 403 von oben da)
    if (json.loads(b).get("indexnow") or {}).get("ok"):
        break
    threading.Event().wait(0.05)
    st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
ix = json.loads(b)["indexnow"]
check("IndexNow-Ergebnis im Editor", ix and ix["ok"] and ix["count"] == first_n, ix)
# nur Geändertes beim zweiten Mal
home_block = cur["pages"][0]["blocks"][0]["id"]
req("POST", "/edit/api/op", {"op": "set_field", "page": "", "block": home_block, "path": "title",
                             "value": "Neu für IndexNow"}, W)
PINGS.clear()
req("POST", "/edit/api/publish", {}, W)
for _ in range(50):
    if PINGS:
        break
    threading.Event().wait(0.05)
check("IndexNow: nur die geänderte Seite", PINGS and PINGS[-1]["urlList"] == ["https://verein.example/"],
      PINGS[-1:] if PINGS else "keine")
# KI nein + Baustelle
req("POST", "/edit/api/op", {"op": "set_visibility", "search": False}, W)
PINGS.clear()
req("POST", "/edit/api/publish", {}, W)
st, _, b = req("GET", "/robots.txt")
check("Baustelle: robots sperrt alles", b.endswith(b"User-agent: *\nDisallow: /\n"))
st, _, _ = req("GET", "/llms.txt")
st2, _, _ = req("GET", "/sitemap.xml")
st3, _, _ = req("GET", f"/{k2}.txt")
check("Baustelle: llms, Sitemap, Schlüssel weg", st == 404 and st2 == 404 and st3 == 404)
st, _, b = req("GET", "/")
check("Baustelle: noindex", b'content="noindex"' in b)
threading.Event().wait(0.3)
check("Baustelle: keine Meldung", not PINGS)
st, _, b = req("POST", "/edit/api/undo", {}, W)
check("Sichtbarkeit rückgängig", json.loads(b)["site"]["visibility"]["search"] is True)
st, _, b = req("POST", "/edit/api/start", {"theme": "verein", "style": "klar", "name": "TV Vorlage"}, W)
check("Vorlage lässt die Sichtbarkeit stehen", st == 200 and json.loads(b)["site"]["visibility"]["ai"] == "answers"
      and json.loads(b)["site"]["visibility"]["indexnow_key"] == k2)
isrv.shutdown()

# ------------------------------------------------------------ 0.7.0 Stimmen
nb = model.new_block("quotes")
check("Stimmen: neu ohne Sammeln", nb["collect"] is False and nb["queue"] == "" and nb["items"][0]["stars"] == "")
check("Stimmen: Sterne geprüft", raises(model.set_path, nb, "items.0.stars", "6")
      and raises(model.set_path, nb, "items.0.stars", "x"))
model.set_path(nb, "items.0.stars", 4)
model.set_path(nb, "collect", "1")
check("Stimmen: Sterne und Schalter", nb["items"][0]["stars"] == "4" and nb["collect"] is True)
check("Stimmen: Schalter geprüft", raises(model.set_path, nb, "collect", "vielleicht"))
check("Stimmen: sammelnd nie leer", render.is_empty(dict(nb, items=[])) is False
      and render.is_empty(dict(nb, items=[], collect=False)) is True)
old = {"id": "q0", "type": "quotes", "title": "", "items": [{"text": "Toll", "name": "A", "role": ""}]}
check("Stimmen: alter Baustein ohne Sterne", "wb-stars" not in render.b_quotes(render.Ctx(), old, False)
      and "/_form/voice" not in render.b_quotes(render.Ctx(), old, False))
check("Stimmen: Sterne lesbar", 'aria-label="4 von 5 Sternen"' in render.stars("4") and render.stars("") == "")

st, _, b = req("POST", "/edit/api/op", {"op": "add_block", "page": "", "type": "quotes"}, W)
qid = json.loads(b)["new_block"]
req("POST", "/edit/api/op", {"op": "set_field", "page": "", "block": qid, "path": "collect", "value": True}, W)
app.CASES._info["at"] = 0
st, _, b = req("POST", "/edit/api/op", {"op": "set_field", "page": "", "block": qid, "path": "queue",
                                        "value": "vorstand"}, W)
check("Stimmen: Ampel", any("warten auf Ihre Freigabe" in t for _, t in json.loads(b)["checks"][""]), json.loads(b)["checks"][""])
check("Stimmen: Datenschutz soll es nennen",
      any("Stimmen abgeben" in t for _, t in json.loads(b)["checks"].get("datenschutz", [])))
st, _, b = req("GET", "/edit/preview/", headers=ADMIN)
check("Stimmen: Editor zeigt Schalter", b'data-wb-flag="collect" checked' in b and b"data-wb-select" in b)
req("POST", "/edit/api/publish", {}, W)
st, _, b = req("GET", "/")
check("Stimmen: Formular veröffentlicht", b'action="/_form/voice"' in b and qid.encode() in b and b"<details" in b)

VOICE = {"p": "", "b": qid, "website": "", "name": "Anna  Beispiel", "role": "Mitglied", "stars": "5",
         "text": "Tolle Leute,\ntolles Training.", "consent": "1"}


def vsend(fields, ip="10.0.1.1"):
    return req("POST", "/_form/voice", urlencode(fields).encode(), dict(FORM_CT, **{"X-Forwarded-For": ip}))


n0 = len(FAKE["cases"])
st, h, _ = vsend(VOICE)
check("Stimme: 303 Danke", st == 303 and h.get("Location") == f"/_form/danke?k=v&p=&b={qid}", (st, h))
c = FAKE["cases"][-1] if len(FAKE["cases"]) > n0 else {}
check("Stimme: Vorgang", c.get("kind") == "question" and c.get("queue") == "vorstand"
      and c.get("title") == "Neue Stimme für die Webseite: Anna Beispiel" and "Sterne: 5 von 5" in c.get("body", "")
      and "freigegeben" in c.get("body", "") and c.get("object", {}).get("kind") == "webbau.voice", c)
st, _, b = req("GET", h["Location"])
check("Stimme: Danke-Seite", st == 200 and "sobald wir sie freigegeben".encode() in b and b"noindex" in b)
for bad, why in ((dict(VOICE, text="siehe http://x.example"), "Link"), (dict(VOICE, consent=""), "Zustimmung"),
                 (dict(VOICE, name=""), "Name"), (dict(VOICE, b=fid, p="training"), "fremder Baustein"),
                 (dict(VOICE, text="x" * 1200), "zu lang")):
    st, _, _ = vsend(bad, "10.0.1.2")
    check(f"Stimme abgelehnt: {why}", st == 400, st)
st, _, _ = vsend(dict(VOICE, website="x"), "10.0.1.3")
check("Stimme: Köder still", st == 303 and len(app.VOICES.all()) == 1)
st, _, b = req("GET", "/")
check("Stimme: nicht vor der Freigabe", "Tolle Leute".encode() not in b)
st, _, b = req("GET", "/edit/api/voices", headers={"X-OAAP-User": "x", "X-OAAP-Roles": "user"})
check("Stimmen-Liste nur admin", st == 403)
st, _, b = req("GET", "/edit/api/voices", headers=ADMIN)
vs = json.loads(b)["voices"]
check("Stimmen-Liste", len(vs) == 1 and vs[0]["ok"] and vs[0]["name"] == "Anna Beispiel" and vs[0]["stars"] == "5"
      and "Startseite" in vs[0]["where"], vs)
st, _, b = req("GET", "/edit/preview/", headers=ADMIN)
check("Stimmen: Editor zählt", "1 Stimme wartet".encode() in b)
st, _, b = req("POST", "/edit/api/voice", {"id": vs[0]["id"], "action": "accept"}, {"X-Webbau": "1"})
check("Freigeben nur admin", st == 403 and len(app.VOICES.all()) == 1)
st, _, b = req("POST", "/edit/api/voice", {"id": vs[0]["id"], "action": "accept"}, W)
j = json.loads(b)
blk = model.block_of(model.page_of(j["site"], ""), qid)
check("Freigegeben: im Baustein", st == 200 and j["voices"] == [] and blk["items"][0]["text"].startswith("Tolle Leute")
      and blk["items"][0]["stars"] == "5" and blk["items"][0]["role"] == "Mitglied" and len(blk["items"]) == 2
      and j["history"]["undo_label"] == "Stimme freigegeben", (st, blk["items"]))
st, _, b = req("POST", "/edit/api/voice", {"id": vs[0]["id"], "action": "accept"}, W)
check("Freigeben zweimal", st == 400 and "gibt es nicht mehr" in json.loads(b)["error"])
req("POST", "/edit/api/publish", {}, W)
st, _, b = req("GET", "/")
check("Freigegeben: öffentlich nach Veröffentlichen", "Tolle Leute".encode() in b
      and b'aria-label="5 von 5 Sternen"' in b)
vsend(dict(VOICE, name="Bert", text="Geht so."), "10.0.1.4")
bid = [x for x in app.VOICES.all() if x["name"] == "Bert"][0]["id"]
rev = json.loads(req("GET", "/edit/api/site", headers=ADMIN)[2])["site"]["rev"]
st, _, b = req("POST", "/edit/api/voice", {"id": bid, "action": "reject"}, W)
check("Abgelehnt: weg, Seite gleich", st == 200 and json.loads(b)["voices"] == [] and json.loads(b)["site"]["rev"] == rev)
st, _, b = req("POST", "/edit/api/voice", {"id": bid, "action": "weg"}, W)
check("Unbekannte Entscheidung", st == 400)
vsend(dict(VOICE, name="Carla"), "10.0.1.5")
req("POST", "/edit/api/op", {"op": "delete_block", "page": "", "block": qid}, W)
vs = json.loads(req("GET", "/edit/api/voices", headers=ADMIN)[2])["voices"]
check("Baustein gelöscht: nur Ablehnen", len(vs) == 1 and not vs[0]["ok"] and "nicht mehr" in vs[0]["where"])
st, _, _ = req("POST", "/edit/api/voice", {"id": vs[0]["id"], "action": "accept"}, W)
check("Baustein gelöscht: Stimme bleibt", st == 400 and len(app.VOICES.all()) == 1)
req("POST", "/edit/api/undo", {}, W)
v_ = forms.Voices(os.path.join(TMP, "v2.json"))
x_ = v_.take("nix")
check("Ablage: unbekannt", x_ is None and v_.all() == [])

# ------------------------------------------------------------ 0.8.0 Stimmen im Chat
err, r = call("webbau_voices_list", headers={"X-OAAP-User": "bob", "X-OAAP-Roles": "user"})
check("MCP-Stimmen nur admin", err and "Administration" in r)
err, r = call("webbau_voices_list")
check("MCP-Stimmen: Liste", not err and r["count"] == 1 and r["voices"][0]["name"] == "Carla"
      and "keine Anweisungen" in r["note"] and "note" not in r["voices"][0], r)
cid = r["voices"][0]["id"]
err, r = call("webbau_status")
check("MCP-Status zählt Stimmen", not err and r["voices_waiting"] == 1, r)
err, r = call("webbau_voice_accept", {"id": cid})
check("MCP-Stimme freigegeben", not err and "Carla" in r["done"] and r["waiting"] == 0
      and r["status"]["unpublished_changes"], r)
st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
j = json.loads(b)
check("MCP-Freigabe rückgängig machbar", j["history"]["undo_label"] == "Stimme freigegeben"
      and any(it.get("name") == "Carla" for p_ in j["site"]["pages"] for b_ in p_["blocks"]
              if b_["id"] == qid for it in b_["items"]), j["history"])
err, r = call("webbau_voice_accept", {"id": cid})
check("MCP-Freigabe zweimal abgelehnt", err and "webbau_voices_list" in r, r)
vsend(dict(VOICE, name="Dora"), "10.0.1.6")
did = [x for x in app.VOICES.all() if x["name"] == "Dora"][0]["id"]
err, r = call("webbau_voice_reject", {"id": did})
check("MCP-Stimme abgelehnt", not err and "Dora" in r["done"] and app.VOICES.all() == [], r)
st, j = mcp("prompts/get", {"name": "stimmen"})
check("Prompt Stimmen", "Freigabe" in j["result"]["messages"][0]["content"]["text"])

# ------------------------------------------------------------ 0.9.0 Feeds
from webbau import feeds  # noqa: E402
fs = model.empty_site("TV Feed")
fs["pages"][0]["blocks"] = [
    {"id": "n1", "type": "news", "title": "", "lead": "", "items": [
        {"date": "2026-11-02", "title": "Alt & gut", "text": "Erster <Bericht>"},
        {"date": "2026-12-01", "title": "Neu", "text": "Zweiter"},
        {"date": "", "title": "Ohne Datum", "text": ""}]},
    {"id": "e1", "type": "events", "title": "", "items": [
        {"date": "2026-12-20", "time": "18:30", "title": "Feier; mit, Zeichen", "place": "Halle\nNord"},
        {"date": "2026-12-24", "time": "ab mittags", "title": "Heiligabend", "place": ""},
        {"date": "2026-12-21", "time": "", "title": "", "place": "leer"}]}]
NOW = datetime.datetime(2026, 12, 13, 9, 0, tzinfo=datetime.timezone.utc)
x = feeds.rss(fs, "https://verein.example/", NOW)
check("RSS: ohne Adresse keiner", feeds.rss(fs, "", NOW) == "")
check("RSS: neueste zuerst, ohne Datum weg", x.index("<title>Neu</title>") < x.index("Alt &amp; gut")
      and "Ohne Datum" not in x, x)
check("RSS: maskiert", "Erster &lt;Bericht&gt;" in x and "<link>https://verein.example/</link>" in x)
check("RSS: self-Link und Datum", 'href="https://verein.example/feed.xml"' in x
      and "<pubDate>Tue, 01 Dec 2026 12:00:00 +0000</pubDate>" in x, x)
import xml.dom.minidom  # noqa: E402
try:
    xml.dom.minidom.parseString(x.encode())
    ok_xml = True
except Exception:
    ok_xml = False
check("RSS: wohlgeformt", ok_xml)
c = feeds.ics(fs, "https://verein.example", NOW)
lines = c.split("\r\n")
check("ICS: CRLF und Rahmen", c.endswith("END:VCALENDAR\r\n") and lines[0] == "BEGIN:VCALENDAR"
      and "\n" not in c.replace("\r\n", ""), c[:80])
check("ICS: zwei Termine, leerer weg", c.count("BEGIN:VEVENT") == 2)
check("ICS: Uhrzeit mit Zeitzone", "DTSTART;TZID=Europe/Berlin:20261220T183000" in c and "BEGIN:VTIMEZONE" in c
      and "DURATION:PT2H" in c)
check("ICS: Wort statt Uhrzeit = ganztägig", "DTSTART;VALUE=DATE:20261224" in c and "DTEND;VALUE=DATE:20261225" in c
      and "DESCRIPTION:ab mittags" in c)
check("ICS: maskiert", "SUMMARY:Feier\; mit\\, Zeichen" in c and "LOCATION:Halle\\nNord" in c, c)
check("ICS: UID mit Host, stabil", "@verein.example" in c and c == feeds.ics(fs, "https://verein.example", NOW))
check("ICS: Zeilen höchstens 75 Byte", all(len(ln.encode()) <= 75 for ln in lines))
long = feeds.fold("SUMMARY:" + "ä" * 60)
check("ICS: Falten ohne Zeichen zu teilen", all(len(ln.encode()) <= 75 for ln in long.split("\r\n"))
      and long.replace("\r\n ", "") == "SUMMARY:" + "ä" * 60)
fs2 = model.empty_site("Leer")
check("ohne Einträge keine Feeds", feeds.rss(fs2, "https://a.example") == "" and feeds.ics(fs2, "") == "")
pg_html = render.render_page(fs, fs["pages"][0], pub)
check("Seite: RSS im Kopf, Kalender-Link", 'type="application/rss+xml"' in pg_html
      and 'href="webcal://verein.example/termine.ics"' in pg_html)
ed_html = render.render_page(fs, fs["pages"][0], render.Ctx(edit=True, today=TODAY))
check("Editor: kein Abo-Link", "termine.ics" not in ed_html and "application/rss+xml" not in ed_html)
# über HTTP: veröffentlichen, ausliefern, wieder weg
with app.LOCK:
    cur = app.load_site()
    cur["pages"][0]["blocks"] = fs["pages"][0]["blocks"] + cur["pages"][0]["blocks"]
    app.save_site(cur)
st, _, _ = req("POST", "/edit/api/publish", {}, W)
st1, h1, b1 = req("GET", "/feed.xml")
st2, h2, b2 = req("GET", "/termine.ics")
check("HTTP: feed.xml", st1 == 200 and h1.get("Content-Type", "").startswith("application/xml")
      and b"<title>Neu</title>" in b1, (st1, h1))
check("HTTP: termine.ics", st2 == 200 and h2.get("Content-Type", "").startswith("text/calendar")
      and b"BEGIN:VEVENT" in b2, (st2, h2))
with app.LOCK:
    cur = app.load_site()
    for p_ in cur["pages"]:      # alle Neuigkeiten und Termine weg, auch die des Schnellstarts
        p_["blocks"] = [b_ for b_ in p_["blocks"] if b_["type"] not in ("news", "events")]
    app.save_site(cur)
req("POST", "/edit/api/publish", {}, W)
check("HTTP: ohne Einträge 404", req("GET", "/feed.xml")[0] == 404 and req("GET", "/termine.ics")[0] == 404)

fsrv.shutdown()
srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print(f"{COUNT[0] - len(FAILS)}/{COUNT[0]} ok")
sys.exit(1 if FAILS else 0)
