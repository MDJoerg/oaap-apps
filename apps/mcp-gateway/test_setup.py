"""Die Einrichtungstür des MCP-Gateways (RFC-0104 Stufe 2, mcp-gateway 0.27.0).

    py -3 apps/mcp-gateway/test_setup.py      (auf dem Knoten: python3 …)

Das Gateway läuft echt, per HTTP; daneben eine Papier-Plattform, die die
Quellenliste nennt (eine Hilfe-Instanz mit Tür). Den Katalog liest ein
Papier-`read_catalog`, wie in test_sources.py.

Gehalten wird (§3.1, §3.3, §8 Köder 2 und 3):
  * ohne Schlüssel, mit falschem Schlüssel, mit den Kopfzeilen eines tenant_admin
    allein und ohne OAAP_SETUP_KEY in der Umgebung: 403, nichts angelegt;
  * `dry` ändert nichts und sagt would_make;
  * dieselbe Liste zweimal: made, dann present; die Prüfung danach: present;
  * eine von Hand geänderte Sicht: conflict, die Sicht bleibt, wie der Mensch sie ließ,
    und die Einrichtung hält dort an;
  * eine Ampel, die ein Mensch gesetzt hat: conflict;
  * ein Feld mit Geheimnis-Namen: refused;
  * remove nur, solange das Angelegte unverändert ist; Menschenwerk bleibt;
  * wer die Einrichtung startete, steht in der Prüfspur.
"""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = tempfile.mkdtemp(prefix="mcpgw-setup-")
SETUP_KEY = "oaap-setup-0123456789abcdef-diese-instanz"
os.environ.update({"MCPGW_DATA_DIR": DATA, "MCPGW_MASTER_KEY": "x" * 64,
                   "MCPGW_CATALOG_MINUTES": "0", "OAAP_SETUP_KEY": SETUP_KEY})
sys.path.insert(0, HERE)

fails = passes = 0


def ok(label, cond, detail=""):
    global fails, passes
    fails += not cond
    passes += bool(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {label}")
    if not cond and detail:
        print(f"      {str(detail)[:700]}")


# ------------------------------------------------------- Papier-Plattform (Quellen)
HELP = {"name": "ws-hilfe", "app": "help", "version": "0.4.0", "channel": "production",
        "path": "/mcp", "address": "http://oaap-gateway-1:8140/mcp",
        "door": "http://oaap-gateway-1:8128/platform/mcp/to/ws-hilfe"}

# 0.54.0 (RFC-0119 3c, D15): eine zweite Quelle, damit eine Sicht aus zwei Apps liest
VORG = {"name": "ws-vorgaenge", "app": "vorgaenge", "version": "0.18.0", "channel": "production",
        "path": "/mcp", "address": "http://oaap-gateway-1:8141/mcp",
        "door": "http://oaap-gateway-1:8128/platform/mcp/to/ws-vorgaenge"}


class Plattform(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"v": 1, "sources": [HELP, VORG]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


plat = ThreadingHTTPServer(("127.0.0.1", 0), Plattform)
threading.Thread(target=plat.serve_forever, daemon=True).start()
os.environ["OAAP_MCP_SOURCES_URL"] = f"http://127.0.0.1:{plat.server_port}/platform/mcp/sources"
os.environ["OAAP_MCP_SOURCES_KEY"] = "oaapk_quellen"

import app  # noqa: E402
import books  # noqa: E402
import guard  # noqa: E402

CAT = {"tool": [
    {"name": "help_search", "description": "suchen", "inputSchema": {"type": "object"},
     "annotations": {"readOnlyHint": True}},
    {"name": "help_products", "description": "Produkte", "inputSchema": {"type": "object"},
     "annotations": {"readOnlyHint": True}},
    {"name": "help_request_guide", "description": "Anfrage", "inputSchema": {"type": "object"},
     "annotations": {"readOnlyHint": False}}],
    "prompt": [{"name": "guide", "description": "fuehren"}]}
READS = []


def fake_read(name, person=None):
    READS.append((name, person))
    books.store_catalog(app.DB, name, json.loads(json.dumps(CAT)))
    return True, f"Katalog von „{name}“ gelesen."


app.read_catalog = fake_read

gw = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=gw.serve_forever, daemon=True).start()
GW = f"http://127.0.0.1:{gw.server_address[1]}"
ACTOR = "jörg (Aufbau ws)"


def call(method, path="/oaap/setup", body=None, key=SETUP_KEY, headers=None):
    h = dict(headers or {})
    if key is not None:
        h["Authorization"] = "Bearer " + key
    h.setdefault("X-OAAP-Setup-Actor", ACTOR.encode("utf-8").decode("latin-1"))
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(GW + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw or b"null")
        except ValueError:
            return exc.code, raw.decode("utf-8", "replace")


def results(doc):
    return [r["result"] for r in (doc or {}).get("results", [])]


def counts():
    q = lambda sql: app.DB.execute(sql).fetchone()[0]
    return (q("SELECT COUNT(*) FROM servers"), q("SELECT COUNT(*) FROM views"),
            q("SELECT COUNT(*) FROM items"), q("SELECT COUNT(*) FROM keys"),
            q("SELECT COUNT(*) FROM assistants"), q("SELECT COUNT(*) FROM setup_made"))


ITEMS = [
    {"kind": "refresh", "id": "ws-hilfe"},
    {"kind": "server_light", "id": "ws-hilfe", "light": "green"},
    {"kind": "view", "id": "hilfe", "accesses": ["platform"],
     "tools": {"server": "ws-hilfe", "effect": "read"}},
    {"kind": "profile", "id": "ws-chat", "group": "@ws-chat", "views": ["hilfe"], "ceiling": "yellow"},
    {"kind": "assistant", "id": "hilfe", "title": "Hilfe", "view": "hilfe", "gateway": "ws-werkzeuge",
     "model": "standard", "greeting": "Frag mich zur Plattform.", "visibility": "tenant"},
]
TENANT_ADMIN = {"X-OAAP-User": "anna", "X-OAAP-Roles": "tenant_admin,admin,user",
                "X-OAAP-User-Id": "u-anna"}

print("--- §8 Köder 2: nur der eigene Einrichtungsschlüssel")
st, doc = call("GET", key=None)
ok("GET ohne Schlüssel: 403", st == 403, (st, doc))
st, doc = call("POST", body={"v": 1, "items": ITEMS}, key="oaap-setup-einer-anderen-instanz")
ok("POST mit dem Schlüssel einer anderen Instanz: 403", st == 403, (st, doc))
st, doc = call("POST", body={"v": 1, "items": ITEMS}, key=None, headers=TENANT_ADMIN)
ok("KÖDER: POST mit den Kopfzeilen eines tenant_admin, ohne Schlüssel: 403", st == 403, (st, doc))
st, doc = call("GET", key="", headers=TENANT_ADMIN)
ok("… auch GET mit leerem Bearer und tenant_admin: 403", st == 403, (st, doc))
st, doc = call("POST", body={"v": 1, "items": ITEMS}, key=None,
               headers=dict(TENANT_ADMIN, Authorization="Basic " + SETUP_KEY))
ok("… und der richtige Wert, aber nicht als Bearer: 403", st == 403, (st, doc))
ok("… nichts angelegt", counts() == (0, 0, 0, 0, 0, 0), counts())
del os.environ["OAAP_SETUP_KEY"]
st, doc = call("GET")
st2, _ = call("GET", key="")
ok("ohne OAAP_SETUP_KEY in der Umgebung: jeder Aufruf 403", st == 403 and st2 == 403, (st, st2))
os.environ["OAAP_SETUP_KEY"] = SETUP_KEY

print("--- Form")
st, doc = call("GET")
ok("GET: die Arten, die das Gateway einrichten kann",
   st == 200 and doc == {"v": 1, "kinds": ["refresh", "server_light", "view", "profile", "assistant",
                                     "server", "system", "store"]},
   (st, doc))
st, doc = call("POST", body=b"kein json")
ok("kaputter Körper: 400", st == 400, (st, doc))
st, doc = call("POST", body={"items": ITEMS})
ok("ohne v: 400", st == 400, (st, doc))
st, doc = call("POST", body={"v": 1, "items": [{"kind": "view"}]})
ok("Eintrag ohne id: 400", st == 400, (st, doc))
st, doc = call("GET", "/oaap/setup?kind=quatsch&id=x")
ok("GET mit unbekannter Art: 400", st == 400, (st, doc))

print("--- dry ändert nichts")
before = counts()
st, doc = call("POST", body={"v": 1, "dry": True, "items": ITEMS})
ok("dry: would_make für alle fünf, auch hinter einem noch nicht gelesenen Katalog",
   st == 200 and results(doc) == ["would_make"] * 5, doc)
ok("… nichts angelegt, nichts gelesen", counts() == before and READS == [], (counts(), READS))

print("--- anlegen: made, dann present")
st, doc = call("POST", body={"v": 1, "dry": False, "items": ITEMS})
ok("erster POST: made für alle fünf", st == 200 and results(doc) == ["made"] * 5, doc)
ok("… Antwort in Reihenfolge, je kind und id",
   [(r["kind"], r["id"]) for r in doc["results"]] == [(i["kind"], i["id"]) for i in ITEMS], doc)
srow = books.server_row(app.DB, "ws-hilfe")
ok("refresh: Server aus der Quellenliste, Katalog über die Erkundungs-Tür (ohne Person)",
   srow is not None and srow["auth_kind"] == "platform" and READS and READS[0] == ("ws-hilfe", None),
   (dict(srow) if srow else None, READS))
ok("server_light: red → green", srow["light"] == "green", dict(srow))
vrow = books.view_row(app.DB, "hilfe")
tools = sorted((i["kind"], i["source"], i["effect"]) for i in books.items(app.DB, "hilfe"))
ok("view: Zugang platform, genau die lesenden Tools der Hilfe (kein Prompt, kein schreibendes)",
   vrow["ways"] == "platform" and vrow["max_effect"] == "read"
   and tools == [("tool", "help_products", "read"), ("tool", "help_search", "read")], (dict(vrow), tools))
prof = app.DB.execute("SELECT * FROM keys WHERE label='ws-chat'").fetchone()
ok("profile: Zugangsprofil @ws-chat → hilfe, Decke gelb",
   prof["kind"] == "profile" and prof["groups"] == "@ws-chat" and prof["views"] == "hilfe"
   and prof["ceiling"] == "yellow" and prof["max_effect"] == "read" and not prof["revoked"], dict(prof))
arow = books.assistant_row(app.DB, "hilfe")
ok("assistant: erste Revision @1, Sichtbarkeit Mandant, Modellname standard, mit Systemtext",
   arow["rev"] == 1 and arow["state"] == "active" and arow["doc"]["visibility"] == {"scope": "tenant"}
   and arow["doc"]["model"] == "standard" and arow["doc"]["gateway"] == "ws-werkzeuge"
   and arow["doc"]["system"], arow)
ok("… eine Person aus dem Chat findet das Profil für die Sicht",
   books.match_profile(app.DB, ["@ws-chat"], "hilfe", "@*")["label"] == "ws-chat")
st, doc = call("POST", body={"v": 1, "items": ITEMS})
ok("zweiter POST: present für alle fünf", st == 200 and results(doc) == ["present"] * 5, doc)
ok("… keine zweite Revision", books.assistant_row(app.DB, "hilfe")["rev"] == 1)
st, doc = call("POST", body={"v": 1, "dry": True, "items": ITEMS})
ok("die Prüfung (dry) danach: present für alle fünf", results(doc) == ["present"] * 5, doc)
audit = [(r["actor"], r["action"], r["subject"]) for r in app.DB.execute(
    "SELECT actor,action,subject FROM audit WHERE action LIKE 'setup.%' ORDER BY id")]
ok("Prüfspur: wer die Einrichtung startete (X-OAAP-Setup-Actor), je angelegtem Eintrag",
   len(audit) == 5 and all(a == "setup:" + ACTOR and act == "setup.made" for a, act, _s in audit), audit)
rec = books.setup_record(app.DB, "view", "hilfe")
ok("gemerkt je angelegtem Eintrag: wer, wann, Digest des Wunsches",
   rec and rec["actor"] == ACTOR and rec["at"] and len(rec["wish"]) == 64, dict(rec) if rec else None)

print("--- GET ?kind=&id=")
st, doc = call("GET", "/oaap/setup?kind=view&id=hilfe")
ok("view hilfe: present, ready (Einträge freigegeben und aktiv)",
   st == 200 and doc["state"] == "present" and doc["ready"] is True and doc["kind"] == "view", doc)
st, doc = call("GET", "/oaap/setup?kind=refresh&id=ws-hilfe")
ok("refresh ws-hilfe: present, ready (Katalog hat Tools)", doc["state"] == "present" and doc["ready"], doc)
st, doc = call("GET", "/oaap/setup?kind=assistant&id=hilfe")
ok("assistant hilfe: present, ready", doc["state"] == "present" and doc["ready"] is True, doc)
st, doc = call("GET", "/oaap/setup?kind=profile&id=gibts-nicht")
ok("unbekanntes Profil: absent, nicht ready", doc["state"] == "absent" and doc["ready"] is False, doc)

print("--- 0.30.0 (RFC-0109 §4): GET ?kind= ohne id, die Liste zum Auswählen")
srow = app.DB.execute("SELECT address, credential FROM servers WHERE name='ws-hilfe'").fetchone()
app.DB.execute("UPDATE servers SET credential='geheim-zugang-4711' WHERE name='ws-hilfe'")
app.DB.commit()
lists = {}
for kind in ("refresh", "server_light", "view", "profile", "assistant"):
    st, lists[kind] = call("GET", "/oaap/setup?kind=" + kind)
ok("jede Art antwortet mit einer Liste",
   all(d.get("kind") == k and isinstance(d.get("items"), list) for k, d in lists.items()), lists)
ok("Server: Name und Ampel", lists["server_light"]["items"] == [
    {"id": "ws-hilfe", "title": "ws-hilfe", "light": "green"},
    # die zweite Quelle (0.54.0-Test unten) steht da wie jede neue: rot
    {"id": "ws-vorgaenge", "title": "ws-vorgaenge", "light": "red"}], lists["server_light"])
ok("Sicht, Profil (Obergrenze als Ampel), Assistent (Titel, Revision)",
   [i["id"] for i in lists["view"]["items"]] == ["hilfe"]
   and [(i["id"], i["light"]) for i in lists["profile"]["items"]] == [("ws-chat", "yellow")]
   and lists["assistant"]["items"][0]["id"] == "hilfe"
   and lists["assistant"]["items"][0]["title"].startswith("Hilfe (@1"), lists)
ok("0.55.0 (RFC-0147 §7): ohne Schlüssel nennt die Sicht eine leere Liste",
   lists["view"]["items"][0]["keys"] == [], lists["view"])
books.issue(app.DB, "partner-agent", "test", views=["hilfe"], owner="muster-gmbh")
books.issue(app.DB, "fremde-sicht", "test", views=["hilfe"], owner="x")
app.DB.execute("UPDATE keys SET revoked='2026-12-09T00:00:00Z' WHERE label='fremde-sicht'")
app.DB.commit()
st, lists["view"] = call("GET", "/oaap/setup?kind=view")
ok("0.55.0: die Sicht nennt den gültigen Schlüssel mit Besitzer und Aufrufen, nicht den widerrufenen",
   lists["view"]["items"][0]["keys"] == [{"label": "partner-agent", "owner": "muster-gmbh", "calls": 0}],
   lists["view"])
raw = json.dumps(lists)
key_digests = [r["digest"] for r in app.DB.execute("SELECT * FROM keys") if r["digest"]]
ok("S4: kein Zugang, keine Adresse, kein Schlüssel-Digest in den Listen",
   "geheim-zugang-4711" not in raw and (not srow["address"] or srow["address"] not in raw)
   and not any(d_ in raw for d_ in key_digests), raw[:300])
app.DB.execute("UPDATE servers SET credential=? WHERE name='ws-hilfe'", (srow["credential"],))
app.DB.commit()
st, doc = call("GET", "/oaap/setup?kind=nix")
ok("unbekannte Art ohne id: 400", st == 400, doc)
st, doc = call("GET", "/oaap/setup?kind=view", key="fremd")
ok("Köder: die Liste mit fremdem Schlüssel: 403", st == 403, doc)

print("--- keine Geheimnisse, keine fremden Felder")
st, doc = call("POST", body={"v": 1, "items": [
    dict(ITEMS[2], id="mit-geheimnis", token="abc"),
    {"kind": "view", "id": "tief", "accesses": ["platform"],
     "tools": [{"server": "ws-hilfe", "tool": "help_search", "password": "x"}]},
    {"kind": "profile", "id": "p2", "group": "@ws-chat", "views": ["hilfe"], "credentials": {}}]})
ok("token, password (verschachtelt), credentials: refused (die Einrichtung hält am ersten)",
   results(doc) == ["refused", "refused", "refused"] and "token" in doc["results"][0]["note"]
   and books.view_row(app.DB, "mit-geheimnis") is None and books.view_row(app.DB, "tief") is None, doc)
st, doc = call("POST", body={"v": 1, "dry": True, "items": [
    {"kind": "view", "id": "x", "accesses": ["platform"], "tools": {"server": "ws-hilfe", "effect": "read"},
     "secret": "s"}]})
ok("… auch bei dry", results(doc) == ["refused"], doc)
st, doc = call("POST", body={"v": 1, "items": [{"kind": "supplier", "id": "anthropic"}]})
ok("eine Art, die das Gateway nicht kennt: refused", results(doc) == ["refused"], doc)
st, doc = call("POST", body={"v": 1, "items": [dict(ITEMS[3], id="p3", budget=5)]})
ok("ein unbekanntes Feld: refused", results(doc) == ["refused"] and "budget" in doc["results"][0]["note"], doc)
st, doc = call("POST", body={"v": 1, "items": [dict(ITEMS[4], id="privat", visibility="private")]})
ok("ein privater Assistent: refused (die Einrichtung legt nur Mandanten-Assistenten an)",
   results(doc) == ["refused"] and books.assistant_row(app.DB, "privat") is None, doc)

print("--- §8 Köder 3: was ein Mensch geändert hat, bleibt")
name = next(i["name"] for i in books.items(app.DB, "hilfe") if i["source"] == "help_products")
books.remove_item(app.DB, "anna", "hilfe", "tool", name)          # wie /item-remove
hand = [dict(i) for i in books.items(app.DB, "hilfe")]
st, doc = call("POST", body={"v": 1, "items": ITEMS})
ok("KÖDER: Sicht hilfe von Hand geändert, Einrichtung fortgesetzt → conflict, mit Notiz",
   results(doc)[:3] == ["present", "present", "conflict"] and "help_products" in doc["results"][2]["note"], doc)
ok("… die Sicht ist, wie der Mensch sie ließ", [dict(i) for i in books.items(app.DB, "hilfe")] == hand)
ok("… und die Einrichtung hält dort an (was dahinter steht: nicht ausgeführt)",
   results(doc)[3:] == ["refused", "refused"] and "hält bei view/hilfe" in doc["results"][3]["note"], doc)
st, doc = call("POST", body={"v": 1, "dry": True, "items": ITEMS})
ok("… die Prüfung (dry) sagt es auch und prüft weiter",
   results(doc) == ["present", "present", "conflict", "present", "present"], doc)

books.save_server(app.DB, "anna", "handserver", "http://10.0.0.5:3900/mcp", "none", "yellow",
                  app.guard.clean(dict(app.guard.DEFAULTS)))
st, doc = call("POST", body={"v": 1, "items": [{"kind": "server_light", "id": "handserver", "light": "green"}]})
ok("eine Ampel, die ein Mensch gesetzt hat (gelb): conflict, bleibt gelb",
   results(doc) == ["conflict"] and books.server_row(app.DB, "handserver")["light"] == "yellow", doc)
books.save_view(app.DB, "anna", "handarbeit", "read", ways="platform")
st, doc = call("POST", body={"v": 1, "items": [
    {"kind": "view", "id": "handarbeit", "accesses": ["platform"],
     "tools": {"server": "ws-hilfe", "effect": "read"}}]})
ok("eine Sicht gleichen Namens, von Hand angelegt: conflict, bleibt leer",
   results(doc) == ["conflict"] and not books.items(app.DB, "handarbeit"), doc)

print("--- remove: nur Unverändertes")
st, doc = call("POST", body={"v": 1, "remove": [
    {"kind": "view", "id": "hilfe"}, {"kind": "view", "id": "handarbeit"},
    {"kind": "server_light", "id": "handserver"}]})
ok("die von Hand geänderte Sicht, eine fremde Sicht, eine fremde Ampel: conflict, alles bleibt",
   results(doc) == ["conflict", "conflict", "conflict"] and books.view_row(app.DB, "hilfe")
   and books.view_row(app.DB, "handarbeit")
   and books.server_row(app.DB, "handserver")["light"] == "yellow", doc)
st, doc = call("POST", body={"v": 1, "remove": [
    {"kind": "assistant", "id": "hilfe"}, {"kind": "profile", "id": "ws-chat"},
    {"kind": "server_light", "id": "ws-hilfe"}, {"kind": "refresh", "id": "ws-hilfe"}]})
ok("unverändert Angelegtes: removed; refresh: gone",
   results(doc) == ["removed", "removed", "removed", "gone"], doc)
ok("… der Assistent gelöscht, das Profil widerrufen, die Ampel wieder rot",
   books.assistant_row(app.DB, "hilfe")["state"] == "deleted"
   and app.DB.execute("SELECT revoked FROM keys WHERE label='ws-chat'").fetchone()["revoked"]
   and books.server_row(app.DB, "ws-hilfe")["light"] == "red")
st, doc = call("POST", body={"v": 1, "remove": [{"kind": "profile", "id": "ws-chat"},
                                                {"kind": "assistant", "id": "nie-da"}]})
ok("noch einmal: gone", results(doc) == ["gone", "gone"], doc)

# Eine Sicht, die die Einrichtung angelegt hat und die keiner anfasste, geht.
st, doc = call("POST", body={"v": 1, "items": [
    {"kind": "view", "id": "neu", "accesses": ["platform"],
     "tools": [{"server": "ws-hilfe", "tool": "help_search"}]}]})
st2, doc2 = call("POST", body={"v": 1, "remove": [{"kind": "view", "id": "neu"}]})
ok("view mit Liste von Tools: made, danach unverändert entfernt",
   results(doc) == ["made"] and results(doc2) == ["removed"] and books.view_row(app.DB, "neu") is None,
   (doc, doc2))
ok("Prüfspur: auch removed und conflict mit Name der Einrichtung",
   app.DB.execute("SELECT COUNT(*) FROM audit WHERE action='setup.removed' AND actor=?",
                  ("setup:" + ACTOR,)).fetchone()[0] == 4
   and app.DB.execute("SELECT COUNT(*) FROM audit WHERE action='setup.conflict'").fetchone()[0] >= 3)

print("--- 0.53.0: die Klasse eines Tools aus der Liste")
st, doc = call("POST", body={"v": 1, "items": [
    {"kind": "view", "id": "klasse", "accesses": ["platform"],
     "tools": [{"server": "ws-hilfe", "tool": "help_request_guide", "effect": "read"}]}]})
ok("KÖDER: effect read für ein Tool mit readOnlyHint false: abgelehnt, keine Sicht",
   results(doc) != ["made"] and books.view_row(app.DB, "klasse") is None
   and "nicht als lesend" in json.dumps(doc, ensure_ascii=False), doc)
st, doc = call("POST", body={"v": 1, "items": [
    {"kind": "view", "id": "klasse", "accesses": ["platform"],
     "tools": [{"server": "ws-hilfe", "tool": "help_request_guide"},
               {"server": "ws-hilfe", "tool": "help_search"}]}]})
eff = {i["source"]: i["effect"] for i in books.items(app.DB, "klasse", "tool")}
ok("ohne effect: die Klasse der Quelle (write bzw. read)",
   results(doc) == ["made"] and eff == {"help_request_guide": "write", "help_search": "read"}, (doc, eff))
call("POST", body={"v": 1, "remove": [{"kind": "view", "id": "klasse"}]})

print("--- 0.29.0 (RFC-0109 D12): zurückholen, was die Tür selbst entfernt hat")
BACK = [ITEMS[3], ITEMS[4]]                      # Profil ws-chat, Assistent hilfe -- oben entfernt
st, doc = call("POST", body={"v": 1, "dry": True, "items": BACK})
ok("dry: would_make für Profil und Assistent, mit dem Satz „Holt zurück“",
   results(doc) == ["would_make", "would_make"]
   and all("zurück" in r["note"] for r in doc["results"]), doc)
ok("… dry holt nichts zurück",
   app.DB.execute("SELECT revoked FROM keys WHERE label='ws-chat'").fetchone()["revoked"]
   and books.assistant_row(app.DB, "hilfe")["state"] == "deleted")
st, doc = call("POST", body={"v": 1, "items": BACK})
ok("Lauf nach dem Rückgängig: made, made", results(doc) == ["made", "made"], doc)
prof = app.DB.execute("SELECT * FROM keys WHERE label='ws-chat'").fetchone()
ok("das Profil gilt wieder, wie gewünscht (Gruppe, Sicht, Decke)",
   not prof["revoked"] and prof["kind"] == "profile" and prof["groups"] == "@ws-chat"
   and prof["views"] == "hilfe" and prof["ceiling"] == "yellow", dict(prof))
ok("… eine Person aus dem Chat findet es wieder",
   (books.match_profile(app.DB, ["@ws-chat"], "hilfe", "@*") or {"label": ""})["label"] == "ws-chat")
arow = books.assistant_row(app.DB, "hilfe")
ok("der Assistent ist wieder aktiv, mit einer neuen Revision @2 (die @1 bleibt)",
   arow["state"] == "active" and arow["rev"] == 2
   and app.DB.execute("SELECT COUNT(*) FROM assistant_revisions WHERE id='hilfe'").fetchone()[0] == 2,
   arow)
ok("Prüfspur: profile.revive und assistant.revive mit dem Namen der Einrichtung",
   app.DB.execute("SELECT COUNT(*) FROM audit WHERE action IN ('profile.revive','assistant.revive') "
                  "AND actor=?", ("setup:" + ACTOR,)).fetchone()[0] == 2)
st, doc = call("POST", body={"v": 1, "items": BACK})
ok("noch einmal: present, present (kein zweites Zurückholen)",
   results(doc) == ["present", "present"] and books.assistant_row(app.DB, "hilfe")["rev"] == 2, doc)
st, doc = call("POST", body={"v": 1, "remove": [{"kind": "assistant", "id": "hilfe"},
                                                {"kind": "profile", "id": "ws-chat"}]})
ok("das Zurückgeholte lässt sich wieder entfernen (removed, removed)",
   results(doc) == ["removed", "removed"], doc)
st, doc = call("POST", body={"v": 1, "items": BACK})
ok("… und wieder zurückholen (Rückgängig und Lauf beliebig oft)",
   results(doc) == ["made", "made"], doc)

print("--- KÖDER: was ein Mensch widerrufen oder gelöscht hat, kommt nicht zurück")
books.revoke(app.DB, "ws-chat", "anna")
books.assistant_set_state(app.DB, "hilfe", "deleted", "anna")
st, doc = call("POST", body={"v": 1, "dry": True, "items": BACK})
ok("dry: conflict, conflict, die Notiz sagt „nicht von der Einrichtung“",
   results(doc) == ["conflict", "conflict"]
   and all("nicht von der Einrichtung" in r["note"] for r in doc["results"]), doc)
st, doc = call("POST", body={"v": 1, "items": BACK})
ok("… auch ohne dry: das Profil bleibt widerrufen, der Assistent gelöscht",
   results(doc)[0] == "conflict"
   and app.DB.execute("SELECT revoked FROM keys WHERE label='ws-chat'").fetchone()["revoked"]
   and books.assistant_row(app.DB, "hilfe")["state"] == "deleted", doc)
books.issue(app.DB, "ws-schluessel", "anna", views=["hilfe"])
books.revoke(app.DB, "ws-schluessel", "setup:jemand")
st, doc = call("POST", body={"v": 1, "items": [dict(ITEMS[3], id="ws-schluessel")]})
ok("ein SCHLÜSSEL kommt nie zurück, auch wenn „setup:“ ihn widerrief",
   results(doc) == ["conflict"]
   and app.DB.execute("SELECT revoked FROM keys WHERE label='ws-schluessel'").fetchone()["revoked"], doc)

print("--- 0.31.0 (RFC-0109 §12): ein Server hinter einer Destination")
SRV = {"kind": "server", "id": "sap", "address": "destination:sap/zmcp2/bc/access-support",
       "auth": "propagate", "light": "yellow"}
st, doc = call("POST", body={"v": 1, "dry": True, "items": [SRV]})
ok("dry: would_make, nichts angelegt", results(doc) == ["would_make"]
   and books.server_row(app.DB, "sap") is None, doc)
st, doc = call("POST", body={"v": 1, "items": [SRV]})
srow = books.server_row(app.DB, "sap")
ok("angelegt: Adresse, Verfahren P, Ampel gelb", results(doc) == ["made"] and srow
   and srow["address"] == SRV["address"] and srow["auth_kind"] == "propagate"
   and srow["light"] == "yellow", doc)
st, doc = call("POST", body={"v": 1, "items": [SRV]})
ok("noch einmal: present", results(doc) == ["present"], doc)
st, doc = call("GET", "/oaap/setup?kind=server&id=sap")
ok("der Zustand: da, aber nicht bereit, solange keine Person den Katalog las",
   doc.get("state") == "present" and doc.get("ready") is False, doc)
st, doc = call("GET", "/oaap/setup?kind=server")
ok("die Liste nennt den Server mit Ampel, ohne Adresse",
   {"id": "sap", "title": "sap", "light": "yellow"} in doc.get("items", [])
   and "destination" not in json.dumps(doc), doc)
for bad, word in ((dict(SRV, id="frei", address="https://irgendwo.example/mcp"), "Destination"),
                  (dict(SRV, id="pfad", address="destination:sap/../x"), ".."),
                  (dict(SRV, id="zugang", auth="bearer"), "propagate oder none"),
                  (dict(SRV, id="geheim", token="abc"), "Geheimnisse")):
    st, doc = call("POST", body={"v": 1, "dry": True, "items": [bad]})
    ok(f"Köder {bad['id']}: refused ({word})", results(doc) == ["refused"]
       and word in doc["results"][0]["note"], doc)
books.save_server(app.DB, "anna", "sap", SRV["address"], "propagate", "red",
                  guard.clean(dict(guard.DEFAULTS)))
st, doc = call("POST", body={"v": 1, "items": [SRV]})
ok("von Hand auf rot gestellt: conflict, bleibt rot", results(doc) == ["conflict"]
   and books.server_row(app.DB, "sap")["light"] == "red" and "Ampel red statt yellow"
   in doc["results"][0]["note"], doc)
st, doc = call("POST", body={"v": 1, "remove": [{"kind": "server", "id": "sap"}]})
ok("remove nach Handarbeit: conflict, der Server bleibt", results(doc) == ["conflict"]
   and books.server_row(app.DB, "sap") is not None, doc)
books.save_server(app.DB, "anna", "sap", SRV["address"], "propagate", "yellow",
                  guard.clean(dict(guard.DEFAULTS)))
st, doc = call("POST", body={"v": 1, "remove": [{"kind": "server", "id": "sap"}]})
ok("wieder wie angelegt: remove entfernt ihn", results(doc) == ["removed"]
   and books.server_row(app.DB, "sap") is None, doc)
st, doc = call("POST", body={"v": 1, "items": [SRV]})
ok("… und ein neuer Lauf legt ihn wieder an", results(doc) == ["made"], doc)

# 0.35.0 (RFC-0116 D9): ein Assistent ohne Sicht über die Einrichtungstür
st, doc = call("POST", body={"v": 1, "items": [{"kind": "assistant", "id": "schreibhilfe",
                                                "title": "Schreibhilfe", "model": "standard"}]})
row = books.assistant_row(app.DB, "schreibhilfe")
ok("Assistent ohne Sicht: angelegt, Systemprompt ohne Werkzeuge", results(doc) == ["made"] and row
   and "view" not in row["doc"] and "keine Werkzeuge" in row["doc"]["system"], doc)
st, doc = call("POST", body={"v": 1, "items": [{"kind": "assistant", "id": "mitgw", "title": "X",
                                                "model": "standard", "gateway": "ws-werkzeuge"}]})
ok("KÖDER: gateway ohne view über die Tür: refused mit Satz", results(doc) == ["refused"]
   and "gateway ohne view" in json.dumps(doc, ensure_ascii=False), doc)

# 0.37.0 (RFC-0117 Stufe 2): die Vorlage aus X-OAAP-Setup-Recipe, `from` im Export
st, doc = call("POST", body={"v": 1, "items": [{"kind": "assistant", "id": "vorlage-a",
                                                "title": "Vorlage A", "model": "standard"}]},
               headers={"X-OAAP-Setup-Recipe": "assistent-leer@1"})
ok("Einrichtung mit Rezept-Kopfzeile: angelegt, Herkunft gemerkt",
   results(doc) == ["made"] and books.assistant_row(app.DB, "vorlage-a")["origin"] == "assistent-leer@1", doc)
exp = books.assistant_export(app.DB, "vorlage-a")["assistants"][0]
ok("… der Export nennt from: recipe:assistent-leer@1, der Assistent selbst nicht",
   exp.get("from") == "recipe:assistent-leer@1"
   and "from" not in books.assistant_row(app.DB, "vorlage-a")["doc"], exp)
ok("… keine zweite Revision durch die Herkunft", books.assistant_row(app.DB, "vorlage-a")["rev"] == 1)
st, doc = call("POST", body={"v": 1, "items": [{"kind": "assistant", "id": "schreibhilfe",
                                                "title": "Schreibhilfe", "model": "standard"}]},
               headers={"X-OAAP-Setup-Recipe": "assistent-leer@1"})
ok("ein vorhandener Assistent (present) bekommt die Herkunft nachgetragen",
   results(doc) == ["present"] and books.assistant_row(app.DB, "schreibhilfe")["origin"] == "assistent-leer@1", doc)
st, doc = call("POST", body={"v": 1, "dry": True, "items": [{"kind": "assistant", "id": "trocken",
                                                             "title": "T", "model": "standard"}]},
               headers={"X-OAAP-Setup-Recipe": "assistent-leer@1"})
ok("dry merkt nichts", results(doc) == ["would_make"] and books.assistant_row(app.DB, "trocken") is None, doc)
st, doc = call("POST", body={"v": 1, "items": [{"kind": "assistant", "id": "ohne-herkunft",
                                                "title": "O", "model": "standard"}]},
               headers={"X-OAAP-Setup-Recipe": "Böse Vorlage; drop"})
ok("KÖDER: eine kaputte Rezept-Kopfzeile wird übergangen, nicht gemerkt",
   results(doc) == ["made"] and books.assistant_row(app.DB, "ohne-herkunft")["origin"] == ""
   and "from" not in books.assistant_export(app.DB, "ohne-herkunft")["assistants"][0], doc)
st, doc = call("POST", body={"v": 1, "items": [{"kind": "assistant", "id": "feld", "title": "F",
                                                "model": "standard", "from": "recipe:x@1"}]})
ok("from als Feld eines Eintrags bleibt unbekannt (die Kopfzeile ist der Weg)",
   results(doc) == ["refused"] and "from" in json.dumps(doc, ensure_ascii=False), doc)

# 0.42.0 (RFC-0119 3a, D11): die Prompts des Servers in der Sicht, zusätzlich zu den Tools
PV = {"kind": "view", "id": "mit-prompts", "accesses": ["platform"],
      "tools": {"server": "ws-hilfe", "effect": "read"}, "prompts": {"server": "ws-hilfe"}}
st, doc = call("POST", body={"v": 1, "dry": True, "items": [PV]})
ok("Sicht mit Prompts, dry: would_make, nichts angelegt",
   results(doc) == ["would_make"] and books.view_row(app.DB, "mit-prompts") is None, doc)
st, doc = call("POST", body={"v": 1, "items": [PV]})
its = books.items(app.DB, "mit-prompts")
kinds = sorted((i["kind"], i["source"], i["effect"]) for i in its)
ok("Sicht mit Prompts: angelegt, lesende Tools und der Prompt (lesend), das schreibende Tool nicht",
   results(doc) == ["made"] and kinds == [("prompt", "guide", "read"), ("tool", "help_products", "read"),
                                          ("tool", "help_search", "read")]
   and "1 Prompt(s)" in doc["results"][0]["note"], (doc, kinds))
st, doc = call("POST", body={"v": 1, "items": [PV]})
ok("… derselbe Lauf noch einmal: present", results(doc) == ["present"], doc)
st, doc = call("POST", body={"v": 1, "items": [dict(PV, id="hilfe")]})
ok("eine vorhandene Sicht ohne Prompts ist nicht „wie gewünscht“: conflict mit Satz",
   results(doc) == ["conflict"] and "guide" in doc["results"][0]["note"], doc)
for bad in ({"server": "ws-hilfe", "name": "guide"}, ["guide"], {"server": 3}):
    st, doc = call("POST", body={"v": 1, "items": [dict(PV, id="p-bad", prompts=bad)]})
    ok(f"KÖDER: prompts in anderer Form ({json.dumps(bad)}): refused, nichts angelegt",
       results(doc) == ["refused"] and books.view_row(app.DB, "p-bad") is None, doc)
st, doc = call("POST", body={"v": 1, "items": [dict(PV, id="p-none", prompts={"server": "gibtsnicht"})]})
ok("KÖDER: Prompts eines unbekannten Servers: refused", results(doc) == ["refused"]
   and books.view_row(app.DB, "p-none") is None, doc)
CAT_SAVED, CAT["prompt"] = CAT["prompt"], []
books.store_catalog(app.DB, "ws-hilfe", json.loads(json.dumps(CAT)))
st, doc = call("POST", body={"v": 1, "items": [dict(PV, id="p-leer")]})
ok("KÖDER: ein Server ohne Prompts: refused mit Satz, die Sicht nicht halb angelegt",
   results(doc) == ["refused"] and "keine Prompts" in json.dumps(doc, ensure_ascii=False)
   and books.view_row(app.DB, "p-leer") is None, doc)
CAT["prompt"] = CAT_SAVED
books.store_catalog(app.DB, "ws-hilfe", json.loads(json.dumps(CAT)))
st, doc = call("POST", body={"v": 1, "remove": [{"kind": "view", "id": "mit-prompts"}]})
ok("remove der unveränderten Sicht mit Prompts: removed", results(doc) == ["removed"]
   and books.view_row(app.DB, "mit-prompts") is None, doc)

# 0.43.0 (RFC-0119 3b, D13): einzelne schreibende Tools desselben Servers
WV = {"kind": "view", "id": "mit-schreiben", "accesses": ["platform"],
      "tools": {"server": "ws-hilfe", "effect": "read"}, "writes": {"help_request_guide": "false"}}
st, doc = call("POST", body={"v": 1, "items": [WV]})
its = sorted((i["source"], i["effect"]) for i in books.items(app.DB, "mit-schreiben"))
ok("writes mit false: nur die lesenden Tools, Sicht liest",
   results(doc) == ["made"] and its == [("help_products", "read"), ("help_search", "read")]
   and books.view_row(app.DB, "mit-schreiben")["max_effect"] == "read", (doc, its))
st, doc = call("POST", body={"v": 1, "items": [dict(WV, writes={"help_request_guide": "true"})]})
ok("… dieselbe Sicht, jetzt angehakt: conflict (nichts ändert sich von selbst)",
   results(doc) == ["conflict"], doc)
WV2 = dict(WV, id="schreibt", writes={"help_request_guide": True})
st, doc = call("POST", body={"v": 1, "items": [WV2]})
its = sorted((i["source"], i["effect"]) for i in books.items(app.DB, "schreibt"))
ok("writes mit true: das schreibende Tool als write dazu, Sicht bis write",
   results(doc) == ["made"] and ("help_request_guide", "write") in its and len(its) == 3
   and books.view_row(app.DB, "schreibt")["max_effect"] == "write", (doc, its))
st, doc = call("POST", body={"v": 1, "items": [WV2]})
ok("… noch einmal: present", results(doc) == ["present"], doc)
for bad, word in (({"help_search": True}, "lesend"), ({"gibtsnicht": True}, "nicht an"),
                  ({"help_request_guide": "ja"}, "true oder false"), (["help_request_guide"], "writes:")):
    st, doc = call("POST", body={"v": 1, "items": [dict(WV, id="w-bad", writes=bad)]})
    ok(f"KÖDER writes {json.dumps(bad)}: refused ({word}), nichts angelegt",
       results(doc) == ["refused"] and word in json.dumps(doc, ensure_ascii=False)
       and books.view_row(app.DB, "w-bad") is None, doc)
st, doc = call("POST", body={"v": 1, "items": [{"kind": "view", "id": "w-liste", "accesses": ["platform"],
                                                "tools": [{"server": "ws-hilfe", "tool": "help_search"}],
                                                "writes": {"help_request_guide": True}}]})
ok("KÖDER writes neben einer Tool-Liste: refused", results(doc) == ["refused"]
   and books.view_row(app.DB, "w-liste") is None, doc)
st, doc = call("POST", body={"v": 1, "remove": [{"kind": "view", "id": "schreibt"}]})
ok("remove der unveränderten schreibenden Sicht: removed", results(doc) == ["removed"], doc)

# 0.44.0 (RFC-0120 Stufe 5): ein Katalog, dem ein Tool fehlt, das der Server inzwischen hat
# (der Zwilling 0.16): refresh in derselben Einrichtung liest ihn neu ein, die Sicht darf es nennen
app.DB.execute("UPDATE catalog SET present = 0 WHERE server = 'ws-hilfe' AND name = "
               "'help_request_guide'")
app.DB.commit()
WG = {"kind": "view", "id": "gewachsen", "accesses": ["platform"],
      "tools": {"server": "ws-hilfe", "effect": "read"}, "writes": {"help_request_guide": True}}
st, doc = call("POST", body={"v": 1, "dry": True, "items": [WG]})
ok("KÖDER ohne refresh: das fehlende Tool -> refused (erst refresh)",
   results(doc) == ["refused"] and "erst refresh" in json.dumps(doc, ensure_ascii=False), doc)
st, doc = call("POST", body={"v": 1, "dry": True, "items": [
    {"kind": "refresh", "id": "ws-hilfe"}, WG]})
ok("mit refresh davor: die Prüfung plant das Neueinlesen, die Sicht wäre anzulegen",
   results(doc) == ["present", "would_make"] and "neu eingelesen" in json.dumps(
       doc, ensure_ascii=False), doc)
st, doc = call("POST", body={"v": 1, "items": [{"kind": "refresh", "id": "ws-hilfe"}, WG]})
its = sorted((i["source"], i["effect"]) for i in books.items(app.DB, "gewachsen"))
ok("… der Lauf: Katalog neu eingelesen, das Tool als write in der Sicht",
   results(doc) == ["present", "made"] and ("help_request_guide", "write") in its, (doc, its))
call("POST", body={"v": 1, "remove": [{"kind": "view", "id": "gewachsen"}]})

# 0.46.0 (Portal 2.20, RFC-0121): ein Ablagesystem und die Ablagetür der genannten Profile
print("--- store: Ablagesystem + Ablagetür")
ST_BASE = [{"kind": "view", "id": "st-sicht", "accesses": ["platform"],
            "tools": {"server": "ws-hilfe", "effect": "read"}},
           {"kind": "profile", "id": "st-chat", "group": "@st-chat", "views": ["st-sicht"]},
           {"kind": "profile", "id": "st-zwei", "group": "@st-zwei", "views": ["st-sicht"]}]
STORE = {"kind": "store", "id": "wiki", "title": "Wiki", "type": "bookstack", "server": "ws-hilfe",
         "light": "yellow", "doors": ["st-chat"]}
stores_of = lambda: {r["label"]: r["stores"] for r in app.DB.execute(
    "SELECT label, stores FROM keys WHERE label LIKE 'st-%'")}
st, doc = call("POST", body={"v": 1, "dry": True, "items": ST_BASE + [STORE]})
ok("dry: store hinter noch nicht angelegten Profilen -> would_make",
   results(doc)[-1] == "would_make", doc)
call("POST", body={"v": 1, "items": ST_BASE})
key = app.DB.execute("SELECT 1 FROM keys WHERE label='st-key'").fetchone()
if not key:
    books.issue(app.DB, "st-key", "test", views=["st-sicht"])
for bad, word in ((dict(STORE, type="svn"), "type ist"), (dict(STORE, server="gibtsnicht"), "erst refresh"),
                  (dict(STORE, doors=["st-key"]), "kein Zugangsprofil"),
                  (dict(STORE, doors=["fehlt"]), "gibt es nicht"), (dict(STORE, id="W!"), "Ablagesystems"),
                  (dict(STORE, token="x"), "Geheimnisse")):
    st, doc = call("POST", body={"v": 1, "items": [bad]})
    ok(f"KÖDER store {word}: refused, nichts angelegt",
       results(doc) == ["refused"] and word in json.dumps(doc, ensure_ascii=False)
       and app.DB.execute("SELECT COUNT(*) FROM store_systems").fetchone()[0] == 0, doc)
ok("… die Ablagetür des Schlüssels blieb aus", stores_of().get("st-key") == 0, stores_of())
st, doc = call("POST", body={"v": 1, "items": [STORE]})
row = app.DB.execute("SELECT * FROM store_systems WHERE name='wiki'").fetchone()
ok("store: made -- Ablagesystem bookstack über ws-hilfe, gelb; Tür nur für st-chat",
   results(doc) == ["made"] and row and row["kind"] == "bookstack" and row["light"] == "yellow"
   and stores_of() == {"st-chat": 1, "st-zwei": 0, "st-key": 0}, (doc, stores_of()))
st, doc = call("POST", body={"v": 1, "items": [STORE]})
ok("dasselbe noch einmal: present", results(doc) == ["present"], doc)
st, doc = call("POST", body={"v": 1, "items": [dict(STORE, title="wiki (anders)")]})
ok("ein anderer Titel ist kein conflict: present, der Titel bleibt",
   results(doc) == ["present"] and app.DB.execute(
       "SELECT title FROM store_systems WHERE name='wiki'").fetchone()[0] == "Wiki", doc)
st, doc = call("POST", body={"v": 1, "items": [dict(STORE, doors=["st-chat", "st-zwei"])]})
ok("eine weitere Tür ist nur ein Dazu: made, das System unverändert",
   results(doc) == ["made"] and stores_of()["st-zwei"] == 1 and "Ablagetür an für st-zwei" in doc["results"][0]["note"],
   (doc, stores_of()))
st, doc = call("POST", body={"v": 1, "items": [dict(STORE, light="green")]})
ok("KÖDER anders dastehendes System (Ampel): conflict, bleibt gelb",
   results(doc) == ["conflict"] and app.DB.execute(
       "SELECT light FROM store_systems WHERE name='wiki'").fetchone()[0] == "yellow", doc)
st, doc = call("GET", "/oaap/setup?kind=store&id=wiki")
ok("GET store: present, ready (Server mit Katalog), Türen genannt",
   st == 200 and doc["state"] == "present" and doc["ready"] and "st-chat" in doc["note"], doc)
st, doc = call("GET", "/oaap/setup?kind=store")
ok("Liste store: das Wiki mit Typ und Ampel, keine Adresse",
   [i["id"] for i in doc["items"]] == ["wiki"] and "bookstack" in doc["items"][0]["title"], doc)
st, doc = call("POST", body={"v": 1, "remove": [{"kind": "store", "id": "wiki"}]})
ok("remove trotz einer von Hand dazugekommenen Tür: removed (Türen gehören nicht dazu)",
   results(doc) == ["removed"] and not app.DB.execute(
       "SELECT 1 FROM store_systems WHERE name='wiki'").fetchone(), doc)
ok("… die Ablagetüren bleiben an", stores_of()["st-chat"] == 1, stores_of())
call("POST", body={"v": 1, "items": [STORE]})
workspaces_mod = __import__("workspaces")
workspaces_mod.save_system(app.DB, "mensch", "wiki", "Wiki", "bookstack", "ws-hilfe", "red")
st, doc = call("POST", body={"v": 1, "remove": [{"kind": "store", "id": "wiki"}]})
ok("KÖDER remove nach Menschenänderung: conflict, bleibt",
   results(doc) == ["conflict"] and app.DB.execute(
       "SELECT 1 FROM store_systems WHERE name='wiki'").fetchone(), doc)

# 0.51.0 (RFC-0133 §3, D3): ein Zugangsprofil bringt mit stores: true seine Ablagetür mit
print("--- profile.stores: Ablagetür am Zugangsprofil")
P3 = {"kind": "profile", "id": "st-drei", "group": "@st-drei", "views": ["st-sicht"], "stores": True}
st, doc = call("POST", body={"v": 1, "dry": True, "items": [P3]})
ok("dry: neues Profil mit stores -> would_make, nennt die Tür, nichts angelegt",
   results(doc) == ["would_make"] and "Ablagetür an" in doc["results"][0]["note"]
   and "st-drei" not in stores_of(), doc)
st, doc = call("POST", body={"v": 1, "items": [P3]})
ok("Profil NACH dem Ablagesystem angelegt: made, Tür an (kein zweiter store-Lauf nötig)",
   results(doc) == ["made"] and stores_of().get("st-drei") == 1 and "Ablagetür an" in doc["results"][0]["note"],
   (doc, stores_of()))
st, doc = call("POST", body={"v": 1, "items": [P3]})
ok("dasselbe noch einmal: present", results(doc) == ["present"], doc)
app.DB.execute("UPDATE keys SET stores=0 WHERE label='st-drei'"); app.DB.commit()
st, doc = call("POST", body={"v": 1, "dry": True, "items": [P3]})
ok("dry: vorhandenes Profil ohne Tür -> would_make", results(doc) == ["would_make"], doc)
st, doc = call("POST", body={"v": 1, "items": [P3]})
ok("vorhandenes Profil ohne Tür: die Tür ist nur ein Dazu -> made, kein conflict",
   results(doc) == ["made"] and stores_of()["st-drei"] == 1, (doc, stores_of()))
st, doc = call("POST", body={"v": 1, "items": [dict(P3, id="st-vier", group="@st-vier", stores=False)]})
ok("stores: false -> Profil ohne Tür", results(doc) == ["made"] and stores_of().get("st-vier") == 0,
   (doc, stores_of()))
st, doc = call("POST", body={"v": 1, "items": [dict(P3, id="st-fuenf", group="@st-fuenf", stores="ja")]})
ok("KÖDER stores: \"ja\" -> refused, nichts angelegt",
   results(doc) == ["refused"] and "st-fuenf" not in stores_of(), doc)
st, doc = call("POST", body={"v": 1, "items": [dict(P3, ceiling="red")]})
ok("KÖDER anders dastehendes Profil mit stores: conflict, Ampel bleibt, keine Tür-Notiz",
   results(doc) == ["conflict"] and app.DB.execute(
       "SELECT ceiling FROM keys WHERE label='st-drei'").fetchone()[0] == "yellow", doc)
key_row = app.DB.execute("SELECT stores FROM keys WHERE label='st-key'").fetchone()
st, doc = call("POST", body={"v": 1, "items": [dict(P3, id="st-key")]})
ok("KÖDER stores auf einem Schlüssel-Etikett: conflict, die Tür des Schlüssels bleibt aus",
   results(doc) == ["conflict"] and app.DB.execute(
       "SELECT stores FROM keys WHERE label='st-key'").fetchone()[0] == key_row[0] == 0, doc)

print("--- 0.54.0: eine Sicht aus mehreren Apps (RFC-0119 3c, D15)")
QUER = [{"kind": "refresh", "id": "ws-vorgaenge"},
        {"kind": "view", "id": "quer", "accesses": ["platform"],
         "tools": [{"server": "ws-hilfe", "effect": "read"},
                   {"server": "ws-vorgaenge", "effect": "read"}]}]
st, doc = call("POST", body={"v": 1, "items": QUER})
quer = {(i["server"], i["name"]) for i in books.items(app.DB, "quer")} if books.view_row(
    app.DB, "quer") else set()
ok("Liste aus {server, effect: read} je App: die Sicht liest beide Server, nur lesende Tools",
   results(doc) == ["made", "made"] and quer == {
       ("ws-hilfe", "help_search"), ("ws-hilfe", "help_products"),
       # gleiche Namen der zweiten Quelle bekommen ihr Präfix (eindeutig je Sicht)
       ("ws-vorgaenge", "ws-vorgaenge_help_search"),
       ("ws-vorgaenge", "ws-vorgaenge_help_products")}, (doc, quer))
st, doc = call("POST", body={"v": 1, "items": QUER})
ok("... ein zweiter Lauf: present, nichts doppelt", results(doc) == ["present", "present"], doc)
st, doc = call("POST", body={"v": 1, "items": [
    {"kind": "view", "id": "quer2", "accesses": ["platform"],
     "tools": [{"server": "ws-hilfe", "effect": "write"}]}]})
ok("KÖDER {server, effect: write} ohne tool: refused -- schreibend nie pauschal",
   results(doc) == ["refused"] and books.view_row(app.DB, "quer2") is None, doc)
st, doc = call("POST", body={"v": 1, "items": [
    {"kind": "view", "id": "quer3", "accesses": ["platform"],
     "tools": [{"server": "gibts-nicht", "effect": "read"}]}]})
ok("KÖDER ein Server, den es nicht gibt: refused", results(doc) == ["refused"], doc)

# 0.57.0 (I-97 Teil 2): „Für den Chat freigeben“ gibt die LESENDEN Tools der Ablage in die
# Plattform-Sichten der Türprofile -- die Lesesicht des Chats (chat 0.35) braucht sie
print("--- 0.57.0: store gibt lesende Tools in die Sichten der Türprofile")
setl = lambda n, l: (app.DB.execute("UPDATE servers SET light=? WHERE name=?", (l, n)), app.DB.commit())
setl("ws-hilfe", "yellow")
setl("ws-vorgaenge", "yellow")
LB = [{"kind": "view", "id": "lese-sicht", "accesses": ["platform"],
       "tools": {"server": "ws-hilfe", "effect": "read"}},
      {"kind": "view", "id": "lese-key", "accesses": ["signin"],
       "tools": {"server": "ws-hilfe", "effect": "read"}},
      {"kind": "profile", "id": "lese-chat", "group": "@lese-chat", "views": ["lese-sicht", "lese-key"]}]
st, doc = call("POST", body={"v": 1, "items": LB})
ok("Grundlage: zwei Sichten + Profil angelegt", results(doc) == ["made", "made", "made"], doc)
src = lambda v: sorted(i["source"] for i in books.items(app.DB, v) if i["server"] == "ws-vorgaenge")
W2 = {"kind": "store", "id": "wiki2", "title": "Wiki 2", "type": "bookstack", "server": "ws-vorgaenge",
      "light": "yellow", "doors": ["lese-chat"]}
st, doc = call("POST", body={"v": 1, "dry": True, "items": [W2]})
ok("dry: would_make nennt die Sicht, nichts freigegeben",
   results(doc) == ["would_make"] and "lese-sicht" in doc["results"][0]["note"]
   and src("lese-sicht") == [], doc)
st, doc = call("POST", body={"v": 1, "items": [W2]})
ok("store: made, die lesenden Tools stehen in der Plattform-Sicht (nie das schreibende)",
   results(doc) == ["made"] and src("lese-sicht") == ["help_products", "help_search"]
   and "lesend freigegeben" in doc["results"][0]["note"], (doc, src("lese-sicht")))
ok("… die Sicht nur mit Zugang Anmeldung bekommt nichts", src("lese-key") == [], src("lese-key"))
ok("… lesend eingetragen", all(i["effect"] == "read" for i in books.items(app.DB, "lese-sicht")
                               if i["server"] == "ws-vorgaenge"))
st, doc = call("POST", body={"v": 1, "items": [W2]})
ok("dasselbe noch einmal: present, nichts doppelt", results(doc) == ["present"]
   and src("lese-sicht") == ["help_products", "help_search"], doc)
st, doc = call("POST", body={"v": 1, "items": [LB[0]]})
ok("das Rezept der Sicht noch einmal: present (das Dazu gilt als Werk der Einrichtung)",
   results(doc) == ["present"], doc)
it = [i for i in books.items(app.DB, "lese-sicht") if i["source"] == "help_search"
      and i["server"] == "ws-vorgaenge"][0]
books.remove_item(app.DB, "mensch", "lese-sicht", "tool", it["name"])
st, doc = call("POST", body={"v": 1, "items": [W2]})
ok("„Erneut freigeben“ nach einer Entfernung: made, das Tool ist wieder da",
   results(doc) == ["made"] and src("lese-sicht") == ["help_products", "help_search"], doc)
# eine grüne Sicht fiele durch die gelbe Ablage ab: sie bleibt unberührt
setl("ws-hilfe", "green")
call("POST", body={"v": 1, "items": [
    {"kind": "view", "id": "gruen-sicht", "accesses": ["platform"],
     "tools": {"server": "ws-hilfe", "effect": "read"}},
    {"kind": "profile", "id": "lese-zwei", "group": "@lese-zwei", "views": ["gruen-sicht"]}]})
st, doc = call("POST", body={"v": 1, "items": [dict(W2, doors=["lese-chat", "lese-zwei"])]})
ok("KÖDER grüne Sicht: Tür an, aber keine Tools; die Sicht bleibt grün, die Notiz sagt warum",
   results(doc) == ["made"] and src("gruen-sicht") == []
   and books.view_light(app.DB, "gruen-sicht") == "green"
   and "gruen-sicht" in doc["results"][0]["note"] and "Unberührt" in doc["results"][0]["note"],
   (doc, src("gruen-sicht")))
st, doc = call("POST", body={"v": 1, "items": [dict(W2, doors=["lese-chat", "lese-zwei"])]})
ok("… noch einmal: present, mit derselben Notiz", results(doc) == ["present"]
   and "Unberührt" in doc["results"][0]["note"], doc)

gw.shutdown()
plat.shutdown()
print("")
print(f"{passes} passed, {fails} failed")
sys.exit(1 if fails else 0)
