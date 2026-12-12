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

from webbau import model, render  # noqa: E402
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
    if body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    c.request(method, path, data, h)
    r = c.getresponse()
    out = r.read()
    return r.status, dict(r.getheaders()), out


st, _, b = req("GET", "/")
check("Platzhalter vor dem ersten Veröffentlichen", st == 200 and b"Hier entsteht" in b)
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
check("sechs Werkzeuge", set(tools) == {"webbau_events_list", "webbau_status", "webbau_event_add",
                                         "webbau_event_update", "webbau_event_delete", "webbau_publish"}, set(tools))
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

srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print(f"{COUNT[0] - len(FAILS)}/{COUNT[0]} ok")
sys.exit(1 if FAILS else 0)
