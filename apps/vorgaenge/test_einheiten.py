"""Rollen nach Einheit (RFC-0152 Stufe 2) gegen einen echten Server im Test.

    python3 apps/vorgaenge/test_einheiten.py

Der Zwilling ist hier eine Attrappe (einheiten.Source mit eigenem Laden und
Anlegen). Erst die Auflösung allein (§5), dann der Leitfall D12 über HTTP:
Angebotsprüfung je Standort durch das Team des Standorts, Freigabe über einem
Betrag durch die obere Einheit; dazu die Seite „Rollen“, ein Schritt ohne
Halter, die neue Zuordnung durch die Leitung, der Zwilling nicht lesbar.
"""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
DATA = tempfile.mkdtemp(prefix="vorgaenge-einheiten-")
os.environ["VORGAENGE_DATA_DIR"] = DATA

import app  # noqa: E402
import einheiten  # noqa: E402
import store  # noqa: E402

fails = 0


def ok(label, cond, detail=""):
    global fails
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}")
    if not cond and detail:
        print(f"      {str(detail)[:600]}")


def urn(n):
    return f"urn:oaap:obj:{n}"


UNITS = [{"id": urn("f"), "code": "F", "title": "Firma", "parent": ""},
         {"id": urn("hh"), "code": "HH", "title": "Hamburg", "parent": urn("f")},
         {"id": urn("hhvt"), "code": "HH-VT", "title": "Vertrieb Hamburg", "parent": urn("hh")},
         {"id": urn("m"), "code": "M", "title": "München", "parent": urn("f")}]

# --- 1. Die Auflösung allein
H = [{"unit": urn("hh"), "role": "angebotspruefung", "kind": "queue", "ref": "vertrieb-hh", "name": "Vertrieb HH"},
     {"unit": urn("m"), "role": "angebotspruefung", "kind": "person", "ref": "u-mia", "name": "Mia"},
     {"unit": urn("f"), "role": "freigabe", "kind": "person", "ref": "u-chef", "name": "Chef"}]
r = einheiten.resolve("angebotspruefung", "HH-VT", UNITS, H, "eingang", "Eingang", 1, "Standort")
ok("Auflösung: HH-VT nicht besetzt -> HH, Bereich mit Pfad",
   r["via"] == "unit" and r["at"] == "HH" and r["holders"][0]["ref"] == "vertrieb-hh"
   and r["path"] == "angebotspruefung für HH-VT: HH-VT: nicht besetzt → HH: Bereich Vertrieb HH", r)
r = einheiten.resolve("freigabe", "HH-VT", UNITS, H, "eingang", "Eingang", 1)
ok("Auflösung: bis zur Wurzel (F), eine Person",
   r["via"] == "unit" and r["at"] == "F" and r["holders"] == [{"kind": "person", "ref": "u-chef", "name": "Chef"}]
   and "HH: nicht besetzt → F: Chef" in r["path"], r)
r = einheiten.resolve("angebotspruefung", "XX", UNITS, H, "eingang", "Eingang", 2)
ok("Auflösung: unbekannte Einheit -> Bereich des Vorgangs",
   r["via"] == "queue" and r["holders"][0]["ref"] == "eingang" and "„XX“ unbekannt → Bereich Eingang" in r["path"], r)
r = einheiten.resolve("angebotspruefung", "", UNITS, H, "eingang", "Eingang", 2, "Standort")
ok("Auflösung: leeres Feld -> Bereich, im Pfad genannt", r["via"] == "queue" and "Feld „Standort“ leer" in r["path"], r)
r = einheiten.resolve("einkauf", "M", UNITS, H, "eingang", "Eingang", 0)
ok("Auflösung: niemand, Bereich ohne Zuständige -> wartet",
   r["via"] == "none" and r["holders"] == [] and "niemand hat die Rolle einkauf für M" in r["path"], r)
loop = [{"id": "a", "code": "A", "title": "A", "parent": "b"}, {"id": "b", "code": "B", "title": "B", "parent": "a"}]
ok("Auflösung: ein Kreis im Baum hält an", [u["code"] for u in einheiten.chain(loop, "A")] == ["A", "B"])
ok("aus dem Zwilling: Kürzel und obere Einheit gelesen, ohne Kürzel übergangen",
   einheiten.units_from_twin([
       {"id": urn("x"), "title": "X", "groups": {einheiten.GROUP: {
           "attributes": {"Kuerzel": {"value": "X"}},
           "relations": [{"key": einheiten.REL_PARENT, "target": urn("f")}]}}},
       {"id": urn("y"), "title": "ohne", "groups": {}}])
   == [{"id": urn("x"), "code": "X", "title": "X", "parent": urn("f")}])


# --- 2. Über HTTP mit einem Zwilling als Attrappe
class Twin:
    def __init__(self):
        self.units = [dict(u) for u in UNITS]
        self.down = False

    def load(self):
        if self.down:
            raise einheiten.Unavailable("Einheiten nicht lesbar (503)")
        return [dict(u) for u in self.units]

    def create(self, code, title, parent):
        u = {"id": urn(code.lower()), "code": code, "title": title, "parent": parent}
        self.units.append(u)
        return {"id": u["id"]}


class FakeAuthz:
    url = "http://fake"

    def grants(self, uid):
        return []


TWIN = Twin()
app.STORE = store.Store(os.path.join(DATA, "t.db"))
app.STORE.org = einheiten.Source(load=TWIN.load, create=TWIN.create)
einheiten.CACHE_SECONDS = 0
app.AUTHZ = FakeAuthz()
S = app.STORE
srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"
ORIGIN = {"Origin": BASE}


def user(uid, roles="user"):
    return {"X-OAAP-User-Id": uid, "X-OAAP-Roles": roles, "X-OAAP-Display-Name": uid}


ADMIN = user("u-admin", "user,tenant_admin")
HANNA = user("u-hanna")      # Zuständige im Eingang des Vertriebs
PIA = user("u-pia")          # Zuständige im Bereich Vertrieb HH
MIA = user("u-mia")          # Person, prüft für München
CHEF = user("u-chef")        # Person, gibt für die Firma frei
OTTO = user("u-otto")        # meldet nur


def call(method, path, headers=None, body=None, ctype=None):
    h = dict(headers or {})
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else (
            urllib.parse.urlencode(body).encode() if isinstance(body, dict) else body.encode())
        h["Content-Type"] = ctype or "application/x-www-form-urlencoded"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=5) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def text(b):
    return b.decode("utf-8", "replace")


def post(who, path, data):
    return call("POST", path, {**who, **ORIGIN}, data)


for w in (ADMIN, HANNA, PIA, MIA, CHEF, OTTO):
    call("GET", "/", w)
S.add_queue("vertrieb", "Vertrieb")
S.add_queue("vertrieb-hh", "Vertrieb HH")
S.add_queue("leer", "Ohne Zuständige")
S.set_member("vertrieb", "u-hanna", "handler", "u-admin")
S.set_member("vertrieb-hh", "u-pia", "handler", "u-admin")

MODEL = """<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:oaap="urn:oaap:bpmn:1"
  id="d" targetNamespace="urn:x">
<bpmn:process id="angebot_standort" name="Angebot je Standort">
 <bpmn:extensionElements>
  <oaap:field name="kunde" type="text" label="Kunde"/>
  <oaap:field name="betrag" type="number" label="Betrag"/>
  <oaap:field name="standort" type="unit" label="Standort"/>
  <oaap:field name="ok" type="choice" choices="ja nein" label="Geprüft"/>
  <oaap:field name="frei" type="choice" choices="ja nein" label="Freigabe"/>
 </bpmn:extensionElements>
 <bpmn:startEvent id="start"/>
 <bpmn:userTask id="erfassen" name="Erfassen" oaap:role="vertrieb" oaap:writes="kunde betrag standort"
   oaap:requires="kunde betrag standort"/>
 <bpmn:userTask id="pruefen" name="Prüfen" oaap:role="angebotspruefung" oaap:unitField="standort"
   oaap:writes="ok" oaap:requires="ok"/>
 <bpmn:exclusiveGateway id="gw" name="groß?" oaap:rule="betrag &gt; 5000"/>
 <bpmn:userTask id="freigeben" name="Freigeben" oaap:role="freigabe" oaap:unitField="standort"
   oaap:writes="frei" oaap:requires="frei"/>
 <bpmn:endEvent id="ende" name="fertig"/>
 <bpmn:sequenceFlow id="f1" sourceRef="start" targetRef="erfassen"/>
 <bpmn:sequenceFlow id="f2" sourceRef="erfassen" targetRef="pruefen"/>
 <bpmn:sequenceFlow id="f3" sourceRef="pruefen" targetRef="gw"/>
 <bpmn:sequenceFlow id="f4" sourceRef="gw" targetRef="freigeben" oaap:option="ja"/>
 <bpmn:sequenceFlow id="f5" sourceRef="gw" targetRef="ende" oaap:option="nein"/>
 <bpmn:sequenceFlow id="f6" sourceRef="freigeben" targetRef="ende"/>
</bpmn:process>
</bpmn:definitions>
"""
S.publish_process("angebot", MODEL.encode(), "u-admin", "Admin")

# --- Seite „Rollen“
st, b, _ = call("GET", "/rollen", ADMIN)
ok("Rollen: Admin sieht den Baum und die Formulare",
   st == 200 and "HH-VT" in text(b) and "Vertrieb Hamburg" in text(b) and "Halter eintragen" in text(b)
   and "Neue Einheit" in text(b) and "<option value='angebotspruefung'>" in text(b), st)
st, b, _ = call("GET", "/rollen", HANNA)
ok("Rollen: Bearbeiterin sieht die Seite ohne Formulare", st == 200 and "Halter eintragen" not in text(b), st)
st, b, _ = call("GET", "/rollen", OTTO)
ok("Rollen: wer keinen Bereich bearbeitet, nicht (403)", st == 403, st)
st, b, _ = post(HANNA, "/rollen", {"op": "unit", "code": "B", "title": "Berlin", "parent": urn("f")})
ok("Rollen: Bearbeiterin legt keine Einheit an (400)", st == 400 and len(TWIN.units) == 4, st)
st, b, h = post(ADMIN, "/rollen", {"op": "unit", "code": "B", "title": "Berlin", "parent": urn("f")})
ok("Rollen: Admin legt eine Einheit im Zwilling an", st == 303 and any(u["code"] == "B" for u in TWIN.units), (st, text(b)[:300]))
st, b, _ = post(ADMIN, "/rollen", {"op": "unit", "code": "b", "title": "doppelt", "parent": ""})
ok("Rollen: ein Kürzel nur einmal (auch in anderer Schreibung)", st == 400 and "gibt es schon" in text(b), st)
st, b, _ = post(ADMIN, "/rollen", {"op": "unit", "code": "X Y", "title": "x", "parent": ""})
ok("Rollen: Kürzel ohne Leerzeichen", st == 400 and "Leerzeichen" in text(b), st)
for unit, role, holder in [(urn("hh"), "angebotspruefung", "queue:vertrieb-hh"),
                           (urn("m"), "angebotspruefung", "person:u-mia"),
                           (urn("f"), "freigabe", "person:u-chef")]:
    st, b, _ = post(ADMIN, "/rollen", {"op": "holder", "unit": unit, "role": role, "holder": holder})
ok("Rollen: drei Halter eingetragen", st == 303 and len(S.holders()) == 3, (st, S.holders()))
st, b, _ = post(ADMIN, "/rollen", {"op": "holder", "unit": urn("hh"), "role": "a b", "holder": "queue:vertrieb"})
ok("Rollen: Rollenname mit Leerzeichen abgelehnt", st == 400 and "Rolle" in text(b), st)
st, b, _ = post(ADMIN, "/rollen", {"op": "holder", "unit": urn("nix"), "role": "x", "holder": "queue:vertrieb"})
ok("Rollen: unbekannte Einheit abgelehnt", st == 400 and "Einheit" in text(b), st)
st, b, _ = post(ADMIN, "/rollen", {"op": "holder", "unit": urn("hh"), "role": "x", "holder": "person:u-niemand"})
ok("Rollen: Person, die die App nie öffnete, abgelehnt", st == 400 and "nie geöffnet" in text(b), st)
st, b, _ = post(HANNA, "/rollen", {"op": "holder", "unit": urn("hh"), "role": "x", "holder": "queue:vertrieb"})
ok("Rollen: Bearbeiterin trägt keine Halter ein (400)", st == 400 and len(S.holders()) == 3, st)
st, b, _ = call("GET", "/rollen", ADMIN)
ok("Rollen: Halter stehen an ihrer Einheit",
   "<code>angebotspruefung</code>: Bereich Vertrieb HH" in text(b) and "<code>freigabe</code>: u-chef" in text(b), text(b)[-1500:])


def new_case(queue="vertrieb"):
    st, b, h = post(OTTO, "/neu", {"kind": "internal", "queue": queue, "title": "Angebot", "body": "x",
                                   "process": "angebot"})
    return h.get("Location", "").rsplit("/", 1)[-1]


def step(who, num, sid, **vals):
    return post(who, f"/v/{num}/schritt", {"_step": sid, "_done": "1", **vals})


def proc(num):
    return S.get(num)["tech"]["process"]


# --- Leitfall D12: Hamburg, großer Betrag
n1 = new_case()
st, b, _ = call("GET", f"/v/{n1}", HANNA)
ok("Formular: der Standort ist eine Auswahl der Einheiten",
   "<option value='HH-VT'>HH-VT – Vertrieb Hamburg</option>" in text(b), text(b)[:200])
st, b, _ = step(HANNA, n1, "erfassen", kunde="Müller", betrag="8000", standort="XX")
ok("Erfassen: unbekannte Einheit abgelehnt", st == 400 and "„XX“ gibt es nicht" in text(b), text(b)[-400:])
st, b, _ = step(HANNA, n1, "erfassen", kunde="Müller", betrag="8000", standort="HH-VT")
p = proc(n1)
ok("D12: Prüfen löst sich für HH-VT nach oben in den Bereich Vertrieb HH auf",
   st == 303 and p["at"] == "pruefen" and p["assign"]["via"] == "unit" and p["assign"]["at"] == "HH"
   and p["assign"]["holders"][0]["ref"] == "vertrieb-hh", p)
c = S.get(n1)
ok("D12: der Pfad steht im Verlauf, der Bereich liest als Beobachter mit",
   any("HH-VT: nicht besetzt → HH: Bereich Vertrieb HH" in e["text"] for e in c["entries"])
   and "vertrieb-hh" in c["observers"], (c["observers"], [e["text"] for e in c["entries"]][-3:]))
st, b, _ = step(HANNA, n1, "pruefen", ok="ja")
ok("D12: die Bearbeiterin des Eingangs darf den Schritt nicht mehr (400)", st == 400 and proc(n1)["at"] == "pruefen", st)
st, b, _ = call("GET", f"/v/{n1}", PIA)
ok("D12: Pia (Vertrieb HH) sieht den Vorgang mit Formular und Zuordnung",
   st == 200 and "Zuordnung: angebotspruefung für HH-VT" in text(b) and "/schritt" in text(b), st)
rows = S.listing(queues=["vertrieb-hh"])
ok("D12: der Vorgang steht in der Liste von Vertrieb HH", any(r["number"] == n1 for r in rows))
st, b, _ = step(PIA, n1, "pruefen", ok="ja")
p = proc(n1)
ok("D12: Freigabe über 5000 geht an die obere Einheit (F: Chef)",
   st == 303 and p["at"] == "freigeben" and p["assign"]["at"] == "F" and p["assign"]["holders"][0]["ref"] == "u-chef", p)
st, b, _ = call("GET", f"/v/{n1}", CHEF)
ok("D12: der Chef (Person) liest den Vorgang", st == 200 and "Zuordnung: freigabe für HH-VT" in text(b), st)
st, b, _ = step(PIA, n1, "freigeben", frei="ja")
ok("D12: Pia gibt nicht frei (400)", st == 400, st)
st, b, _ = step(CHEF, n1, "freigeben", frei="ja")
ok("D12: der Chef gibt frei, der Vorgang ist zu", st == 303 and S.get(n1)["status"] == "closed", (st, text(b)[-300:]))

# --- München, kleiner Betrag: eine Person prüft, die Regel beendet
n2 = new_case()
step(HANNA, n2, "erfassen", kunde="Huber", betrag="900", standort="M")
p = proc(n2)
ok("München: Prüfen geht an Mia (Person an M)", p["assign"]["holders"] == [{"kind": "person", "ref": "u-mia", "name": "u-mia"}], p)
st, b, _ = call("GET", f"/v/{n2}", MIA)
ok("München: Mia liest den Vorgang und findet ihn in ihrer Liste",
   st == 200 and any(r["number"] == n2 for r in S.listing(involved="u-mia")), st)
st, b, _ = step(MIA, n2, "pruefen", ok="ja")
ok("München: Mia prüft, 900 endet ohne Freigabe", st == 303 and S.get(n2)["status"] == "closed", st)

# --- Niemand hat die Rolle: Bereich ohne Zuständige, dann neu zuordnen
S.remove_holder(urn("m"), "angebotspruefung", "person", "u-mia")
n3 = new_case("leer")
step(ADMIN, n3, "erfassen", kunde="Kunz", betrag="100", standort="M")
p = proc(n3)
ok("niemand: der Schritt wartet sichtbar, der Pfad nennt es",
   p["at"] == "pruefen" and p["assign"]["via"] == "none" and "niemand hat die Rolle angebotspruefung für M" in p["assign"]["path"], p)
st, b, _ = call("GET", f"/v/{n3}", ADMIN)
ok("niemand: die Seite zeigt es und bietet der Leitung „Zuordnung neu prüfen“",
   "niemand hat die Rolle" in text(b) and "/zuordnen" in text(b), st)
post(ADMIN, "/rollen", {"op": "holder", "unit": urn("m"), "role": "angebotspruefung", "holder": "person:u-mia"})
st, b, _ = post(MIA, f"/v/{n3}/zuordnen", {})
ok("neu zuordnen: nicht für Mia (keine Leitung)", st in (400, 404) and proc(n3)["assign"]["via"] == "none", st)
st, b, _ = post(ADMIN, f"/v/{n3}/zuordnen", {})
p = proc(n3)
ok("neu zuordnen: die Leitung löst neu auf -> Mia, mit Eintrag",
   st == 303 and p["assign"]["via"] == "unit" and p["assign"]["holders"][0]["ref"] == "u-mia"
   and any(e["data"].get("event") == "assigned" for e in S.get(n3)["entries"]), p)
st, b, _ = post(ADMIN, f"/v/{n3}/feld", {"name": "standort", "value": "HH", "text": "falscher Standort"})
p = proc(n3)
ok("Feld berichtigt: die Einheit des Schritts geändert -> neu aufgelöst (HH: Vertrieb HH)",
   st == 303 and p["assign"]["at"] == "HH" and "vertrieb-hh" in S.get(n3)["observers"], p)

# --- Chat: dieselbe Zuordnung, die Einheiten als Auswahl
RPC = {"n": 0}


def tool(who, name, args):
    RPC["n"] += 1
    st, b, _ = call("POST", "/mcp", who, json.dumps({"jsonrpc": "2.0", "id": RPC["n"], "method": "tools/call",
                                                     "params": {"name": name, "arguments": args}}),
                    "application/json")
    res = json.loads(b)["result"]
    try:
        return res.get("isError"), json.loads(res["content"][0]["text"])
    except ValueError:
        return res.get("isError"), res["content"][0]["text"]


n4 = new_case()
err, f = tool(HANNA, "step_form", {"number": n4})
units_field = next((x for x in f.get("fields", []) if x["name"] == "standort"), {})
ok("Chat: der Standort hat die Kürzel als Auswahl", units_field.get("choices") == ["B", "F", "HH", "HH-VT", "M"], f)
err, f = tool(HANNA, "step_complete", {"number": n4, "step": "erfassen", "values": {"kunde": "K", "betrag": 7000, "standort": "HH-VT"}})
ok("Chat: nach dem Erfassen die Zuordnung im Schritt, Hanna darf nicht mehr",
   not err and "HH: Bereich Vertrieb HH" in f["step"].get("assignment", "") and f["may_act"] is False
   and "Halter der Rolle" in f.get("note", ""), f)
err, f = tool(PIA, "step_form", {"number": n4})
ok("Chat: Pia darf", not err and f["may_act"] is True, f)

# --- Der Zwilling ist nicht lesbar: der Bereich des Vorgangs, und keine Kürzelprüfung
TWIN.down = True
n5 = new_case()
st, b, _ = step(HANNA, n5, "erfassen", kunde="Z", betrag="9000", standort="HH-VT")
p = proc(n5)
ok("Zwilling weg: Rolle fällt auf den Bereich zurück, Pfad nennt den Grund",
   st == 303 and p["assign"]["via"] == "queue" and "Einheiten nicht lesbar" in p["assign"]["path"], p)
st, b, _ = call("GET", "/rollen", ADMIN)
ok("Zwilling weg: die Seite Rollen sagt es", st == 200 and "nicht lesbar" in text(b), st)
TWIN.down = False

# --- Ohne Einheiten (keine Instanz mit Zwilling): wie Stufe 1
S.org = None
n6 = new_case()
step(HANNA, n6, "erfassen", kunde="Q", betrag="100", standort="irgendwas")
p = proc(n6)
ok("ohne Zwilling: keine Zuordnung, Text wird angenommen, Hanna prüft wie in Stufe 1",
   p["at"] == "pruefen" and "assign" not in p and step(HANNA, n6, "pruefen", ok="ja")[0] == 303, p)
st, b, _ = call("GET", "/rollen", ADMIN)
ok("ohne Zwilling: die Seite Rollen erklärt es", st == 200 and "keinen Zugang zum Zwilling" in text(b), st)

srv.shutdown()
print(f"\n{'OK' if not fails else f'{fails} FEHLER'}")
sys.exit(1 if fails else 0)
