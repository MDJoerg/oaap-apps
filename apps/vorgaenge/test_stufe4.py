"""RFC-0152 Stufe 4 (0.30.0) gegen einen echten Server im Test.

    python3 apps/vorgaenge/test_stufe4.py

Parallele Wege (Teilen, Zusammenführen), Fristen (oaap:deadline), Grenzereignisse
mit Zeitgeber (unterbrechend und nicht), Warten, die Statusnotiz an die meldende
Person, die Wiedervorlage, die Prozessansicht mit Diagramm, die Ereignisse und der
Chat mit mehreren offenen Schritten. Die Zeit steuert der Test über den Takt
(`process_tick(now)`); die Kopfzeilen des Gateways setzt der Test.
"""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
DATA = tempfile.mkdtemp(prefix="vorgaenge-stufe4-")
os.environ["VORGAENGE_DATA_DIR"] = DATA

import app  # noqa: E402
import prozess  # noqa: E402
import store  # noqa: E402

fails = 0


def ok(label, cond, detail=""):
    global fails
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}")
    if not cond and detail:
        print(f"      {str(detail)[:600]}")


HEADER = ('<?xml version="1.0" encoding="UTF-8"?>\n'
          '<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" '
          'xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" '
          'xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" '
          'xmlns:di="http://www.omg.org/spec/DD/20100524/DI" '
          'xmlns:oaap="urn:oaap:bpmn:1" id="d" targetNamespace="urn:x">\n')


def di(shapes, edges):
    """BPMNDI wie der Modellierer: je Schritt ein Rechteck, je Fluss zwei Punkte."""
    out = '<bpmndi:BPMNDiagram id="dia"><bpmndi:BPMNPlane id="pl" bpmnElement="P">'
    for sid, (x, y, w, h) in shapes.items():
        out += (f'<bpmndi:BPMNShape id="sh_{sid}" bpmnElement="{sid}">'
                f'<dc:Bounds x="{x}" y="{y}" width="{w}" height="{h}"/></bpmndi:BPMNShape>')
    for fid, (a, b) in edges.items():
        out += (f'<bpmndi:BPMNEdge id="ed_{fid}" bpmnElement="{fid}"><di:waypoint x="{a[0]}" y="{a[1]}"/>'
                f'<di:waypoint x="{b[0]}" y="{b[1]}"/></bpmndi:BPMNEdge>')
    return out + "</bpmndi:BPMNPlane></bpmndi:BPMNDiagram>"


# A: erfassen -> teilen -> (recht | technik) -> zusammen -> abschluss -> Ende; Statusnotiz je Stunde
PARA = HEADER + """
<bpmn:process id="P" name="Auftrag parallel" oaap:statusEvery="PT1H" oaap:statusText="Stand: {schritt}">
 <bpmn:extensionElements>
  <oaap:field name="kunde" type="text" label="Kunde"/>
  <oaap:field name="recht_ok" type="yesno" label="rechtlich in Ordnung"/>
  <oaap:field name="technik_ok" type="yesno" label="technisch machbar"/>
 </bpmn:extensionElements>
 <bpmn:startEvent id="start"/>
 <bpmn:userTask id="erfassen" name="Auftrag erfassen" oaap:writes="kunde" oaap:requires="kunde"/>
 <bpmn:parallelGateway id="teilen" name="teilen"/>
 <bpmn:userTask id="recht" name="Rechtlich prüfen" oaap:writes="recht_ok" oaap:requires="recht_ok"/>
 <bpmn:userTask id="technik" name="Technisch prüfen" oaap:writes="technik_ok" oaap:requires="technik_ok"/>
 <bpmn:parallelGateway id="zusammen" name="zusammen"/>
 <bpmn:userTask id="abschluss" name="Abschließen"/>
 <bpmn:endEvent id="ende" name="fertig"/>
 <bpmn:sequenceFlow id="f1" sourceRef="start" targetRef="erfassen"/>
 <bpmn:sequenceFlow id="f2" sourceRef="erfassen" targetRef="teilen"/>
 <bpmn:sequenceFlow id="f3" sourceRef="teilen" targetRef="recht"/>
 <bpmn:sequenceFlow id="f4" sourceRef="teilen" targetRef="technik"/>
 <bpmn:sequenceFlow id="f5" sourceRef="recht" targetRef="zusammen"/>
 <bpmn:sequenceFlow id="f6" sourceRef="technik" targetRef="zusammen"/>
 <bpmn:sequenceFlow id="f7" sourceRef="zusammen" targetRef="abschluss"/>
 <bpmn:sequenceFlow id="f8" sourceRef="abschluss" targetRef="ende"/>
</bpmn:process>
""" + di({"start": (10, 80, 36, 36), "erfassen": (80, 58, 100, 80), "teilen": (220, 73, 50, 50),
          "recht": (310, 10, 100, 80), "technik": (310, 130, 100, 80), "zusammen": (450, 73, 50, 50),
          "abschluss": (540, 58, 100, 80), "ende": (680, 80, 36, 36)},
         {"f1": ((46, 98), (80, 98)), "f2": ((180, 98), (220, 98)), "f3": ((245, 73), (310, 50)),
          "f4": ((245, 123), (310, 170)), "f5": ((410, 50), (475, 73)), "f6": ((410, 170), (475, 123)),
          "f7": ((500, 98), (540, 98)), "f8": ((640, 98), (680, 98))}) + "</bpmn:definitions>"

# B: pruefen (Frist PT1H; unterbrechend nach PT2H -> eskalieren -> pruefen) -> warten PT30M
#    -> nach (nicht unterbrechend nach PT1H -> erinnern -> Ende e) -> Ende
TIMED = HEADER + """
<bpmn:process id="Fristen" name="Fristen">
 <bpmn:extensionElements><oaap:field name="notiz" type="text" label="Notiz"/></bpmn:extensionElements>
 <bpmn:startEvent id="start"/>
 <bpmn:userTask id="pruefen" name="Prüfen" oaap:deadline="PT1H"/>
 <bpmn:boundaryEvent id="b_hart" name="2 Stunden" attachedToRef="pruefen">
  <bpmn:timerEventDefinition><bpmn:timeDuration>PT2H</bpmn:timeDuration></bpmn:timerEventDefinition>
 </bpmn:boundaryEvent>
 <bpmn:userTask id="eskalieren" name="Eskalation an die Leitung"/>
 <bpmn:intermediateCatchEvent id="warten" name="halbe Stunde warten">
  <bpmn:timerEventDefinition><bpmn:timeDuration>PT30M</bpmn:timeDuration></bpmn:timerEventDefinition>
 </bpmn:intermediateCatchEvent>
 <bpmn:userTask id="nach" name="Nacharbeit"/>
 <bpmn:boundaryEvent id="b_weich" name="1 Stunde" attachedToRef="nach" cancelActivity="false">
  <bpmn:timerEventDefinition><bpmn:timeDuration>PT1H</bpmn:timeDuration></bpmn:timerEventDefinition>
 </bpmn:boundaryEvent>
 <bpmn:userTask id="erinnern" name="Erinnern"/>
 <bpmn:endEvent id="ende_e" name="erinnert"/>
 <bpmn:endEvent id="ende" name="fertig"/>
 <bpmn:sequenceFlow id="t1" sourceRef="start" targetRef="pruefen"/>
 <bpmn:sequenceFlow id="t2" sourceRef="pruefen" targetRef="warten"/>
 <bpmn:sequenceFlow id="t3" sourceRef="b_hart" targetRef="eskalieren"/>
 <bpmn:sequenceFlow id="t4" sourceRef="eskalieren" targetRef="pruefen"/>
 <bpmn:sequenceFlow id="t5" sourceRef="warten" targetRef="nach"/>
 <bpmn:sequenceFlow id="t6" sourceRef="nach" targetRef="ende"/>
 <bpmn:sequenceFlow id="t7" sourceRef="b_weich" targetRef="erinnern"/>
 <bpmn:sequenceFlow id="t8" sourceRef="erinnern" targetRef="ende_e"/>
</bpmn:process>
</bpmn:definitions>"""


def variant(src, old, new):
    assert src.count(old) == 1, old
    return src.replace(old, new)


def refused(xml, *words):
    try:
        prozess.parse(xml)
    except prozess.ModelError as e:
        return all(any(w in r for r in e.reasons) for w in words), e.reasons
    return False, "angenommen"


# --- 1. Der Leser
m = prozess.parse(PARA)
ok("Leser: parallele Gateways laufen (0.30.0), mit Eingängen je Schritt",
   m["steps"]["teilen"]["kind"] == "parallel" and m["steps"]["zusammen"]["in"] == ["f5", "f6"], m["steps"]["zusammen"])
ok("Leser: Statusnotiz am Prozess (alle PT1H, Vorlage)",
   m["status_every"] == "PT1H" and m["status_text"] == "Stand: {schritt}", (m["status_every"], m["status_text"]))
mt = prozess.parse(TIMED)
ok("Leser: Warten, Frist, Grenzereignisse unterbrechend und nicht",
   mt["steps"]["warten"]["kind"] == "wait" and mt["steps"]["warten"]["timer"] == "PT30M"
   and mt["steps"]["b_hart"]["interrupting"] and not mt["steps"]["b_weich"]["interrupting"], mt["steps"]["warten"])
for label, xml, words in (
        ("paralleles Gateway mit oaap:option", variant(PARA, '<bpmn:sequenceFlow id="f3" sourceRef="teilen" targetRef="recht"/>',
                                                       '<bpmn:sequenceFlow id="f3" sourceRef="teilen" targetRef="recht" oaap:option="a"/>'),
         ["keine Optionen"]),
        ("Warten ohne Zeitgeber", variant(TIMED, '<bpmn:timerEventDefinition><bpmn:timeDuration>PT30M</bpmn:timeDuration></bpmn:timerEventDefinition>',
                                          ''), ["nur mit Zeitgeber"]),
        ("Warten mit Nachricht", variant(TIMED, '<bpmn:timerEventDefinition><bpmn:timeDuration>PT30M</bpmn:timeDuration></bpmn:timerEventDefinition>',
                                         '<bpmn:messageEventDefinition/>'), ["warten"]),
        ("statusEvery keine ISO-Dauer", variant(PARA, 'oaap:statusEvery="PT1H"', 'oaap:statusEvery="stündlich"'), ["ISO-Dauer"]),
        ("statusEvery kürzer als eine Stunde", variant(PARA, 'oaap:statusEvery="PT1H"', 'oaap:statusEvery="PT5M"'), ["PT1H"]),
        ("Start mit Zeitgeber nur mit timeCycle oder timeDate (0.31.0)", variant(PARA, '<bpmn:startEvent id="start"/>',
                                                    '<bpmn:startEvent id="start"><bpmn:timerEventDefinition><bpmn:timeDuration>P1D'
                                                    '</bpmn:timeDuration></bpmn:timerEventDefinition></bpmn:startEvent>'), ["timeCycle oder timeDate"])):
    good, why = refused(xml, *words)
    ok(f"Leser lehnt ab: {label}", good, why)
ok("Dauer: P2D, PT1H30M, P1W in Sekunden",
   (prozess.seconds("P2D"), prozess.seconds("PT1H30M"), prozess.seconds("P1W")) == (172800, 5400, 604800))

j = {}
w = prozess.walk(m, {}, [("f2", "teilen")], j)
ok("Wege: teilen -> zwei wartende Aufgaben", w["wait"] == ["recht", "technik"] and not j, w)
w = prozess.walk(m, {}, [("f5", "zusammen")], j)
ok("Wege: ein Weg am Zusammenführen hält an", w["held"] == ["zusammen"] and j == {"zusammen": ["f5"]} and not w["wait"], (w, j))
w = prozess.walk(m, {}, [("f6", "zusammen")], j)
ok("Wege: der zweite führt zusammen und geht weiter", w["joined"] == ["zusammen"] and w["wait"] == ["abschluss"] and not j, (w, j))
ok("Wege: aus einem alten Stand (nur at) wird ein aktiver Schritt",
   list(prozess.active_of({"at": "x", "since": "s", "assign": {"via": "queue"}})) == ["x"])

d = prozess.diagram(PARA)
pic = prozess.svg(m, d, now=["recht"], done=["erfassen"], counts={"technik": 3}, late=["technik"],
                  links={"technik": "/x?a=1&b=2"})
ok("Diagramm: aus BPMNDI gezeichnet, Schritt markiert, Erledigtes blass, Zahl, Verweis maskiert",
   pic.startswith("<svg") and "class='bpmn-task now' data-step='recht'" in pic
   and "class='bpmn-task done' data-step='erfassen'" in pic and ">3</text>" in pic
   and "href='/x?a=1&amp;b=2'" in pic and "<script" not in pic, pic[:300])
ok("Diagramm: ein Modell ohne BPMNDI hat keins", prozess.diagram(TIMED) is None and prozess.svg(mt, None) == "")


# --- 2. Über HTTP und den Store
class FakeAuthz:
    url = "http://fake"

    def grants(self, uid):
        return []


app.STORE = store.Store(os.path.join(DATA, "t.db"), events=True)
app.AUTHZ = FakeAuthz()
S = app.STORE
srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"
ORIGIN = {"Origin": BASE}


def user(uid, roles="user"):
    return {"X-OAAP-User-Id": uid, "X-OAAP-Roles": roles, "X-OAAP-Display-Name": uid}


ADMIN = user("u-admin", "user,tenant_admin")
HANNA = user("u-hanna")
OTTO = user("u-otto")
XAVER = user("u-xaver")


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
            return r.status, r.read().decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), dict(e.headers)


def post(who, path, data):
    return call("POST", path, {**who, **ORIGIN}, data)


for who in (HANNA, OTTO, XAVER):
    call("GET", "/", who)
S.add_queue("vertrieb", "Vertrieb")
S.add_queue("technik", "Technik")
S.set_member("vertrieb", "u-hanna", "handler", "u-admin")
S.set_member("technik", "u-xaver", "handler", "u-admin")
ok("veröffentlichen: beide Modelle", S.publish_process("para", PARA.encode(), "u-admin", "A")["version"] == 1
   and S.publish_process("fristen", TIMED.encode(), "u-admin", "A")["version"] == 1)


def new_case(proc):
    st, b, h = post(OTTO, "/neu", {"kind": "internal", "queue": "vertrieb", "title": f"Fall {proc}",
                                   "body": "x", "process": proc})
    return h.get("Location", "").rsplit("/", 1)[-1]


def proc(num):
    return S.get(num)["tech"]["process"]


def step(who, num, sid, **vals):
    return post(who, f"/v/{num}/schritt", {"_step": sid, "_done": "1", **vals})


def events(kind=None):
    out = [json.loads(r["doc"]) for r in S.event_outbox_due()]
    return [e for e in out if kind is None or e["type"] == f"app.vorgaenge.process.{kind}.v1"]


# A: parallele Wege
n1 = new_case("para")
T0 = time.time()
st, b, _ = step(HANNA, n1, "erfassen", kunde="Müller")
p = proc(n1)
ok("parallel: nach dem Teilen zwei aktive Schritte, at nennt den ersten",
   st == 303 and list(p["active"]) == ["recht", "technik"] and p["at"] == "recht", p)
st, b, _ = call("GET", f"/v/{n1}", HANNA)
ok("Vorgang: beide Formulare, der Ablauf als Bild, der Hinweis auf zwei Schritte",
   st == 200 and b.count("action='/v/" + n1 + "/schritt'") == 2 and "Rechtlich prüfen" in b and "Technisch prüfen" in b
   and "<svg class=bpmn" in b and "an 2 Schritten zugleich" in b and "data-step='recht'" in b, st)
ok("Vorgang: im Bild sind beide Schritte jetzt, erfassen erledigt",
   "class='bpmn-task now' data-step='recht'" in b and "class='bpmn-task now' data-step='technik'" in b
   and "class='bpmn-task done' data-step='erfassen'" in b)
st, b, _ = step(HANNA, n1, "technik", technik_ok="X")
p = proc(n1)
ok("parallel: ein Weg fertig, der andere bleibt, das Zusammenführen wartet",
   st == 303 and list(p["active"]) == ["recht"] and p["joins"] == {"zusammen": ["f6"]}, p)
st, b, _ = step(HANNA, n1, "technik", technik_ok="X")
ok("parallel: der erledigte Schritt noch einmal -> „inzwischen weiter“", st == 400 and "inzwischen weiter" in b, st)

# Prozessansicht, solange der Vorgang an „recht“ steht
st, b, _ = call("GET", "/prozess/para", HANNA)
ok("Prozessansicht: Diagramm mit Zahl je Schritt und Verweis, Tabelle offen",
   st == 200 and "Prozessansicht (Version 1)" in b and "<svg class=bpmn" in b and "schritt=recht#ansicht" in b
   and "1 offene Vorgänge" in b, st)
st, b, _ = call("GET", "/prozess/para?v=1&schritt=recht", HANNA)
ok("Prozessansicht: ein Klick listet die Vorgänge am Schritt", st == 200 and f"/v/{n1}" in b and "An „Rechtlich prüfen“" in b, st)
st, b, _ = call("GET", "/prozess/para?v=1&schritt=recht", XAVER)
ok("Prozessansicht: wer den Vorgang nicht sehen darf, sieht die Zahl, nicht den Vorgang",
   st == 200 and f"/v/{n1}" not in b and "1 weitere in Bereichen, die du nicht siehst" in b, st)
st, b, _ = call("GET", "/prozess/para", OTTO)
ok("Prozessansicht: wer keinen Bereich bearbeitet, nicht (403)", st == 403, st)

# Statusnotiz an die meldende Person
done = S.process_tick(T0 + 1800)
ok("Statusnotiz: nach einer halben Stunde noch keine", not any(n == n1 for n, _ in done), done)
done = S.process_tick(T0 + 3700)
c = S.get(n1)
notes = [e for e in c["entries"] if e["data"].get("status_note")]
ok("Statusnotiz: nach einer Stunde eine, öffentlich, mit dem jetzigen Schritt",
   (n1, "status note") in done and len(notes) == 1 and not notes[0]["internal"]
   and notes[0]["text"] == "Stand: Rechtlich prüfen", (done, notes))
st, b, _ = call("GET", f"/v/{n1}", OTTO)
ok("Statusnotiz: die meldende Person liest sie", st == 200 and "Stand: Rechtlich prüfen" in b and "id=prozess" not in b, st)
S.process_tick(T0 + 4000)
ok("Statusnotiz: nicht vor der nächsten Stunde noch einmal",
   len([e for e in S.get(n1)["entries"] if e["data"].get("status_note")]) == 1)
st, b, _ = post(OTTO, f"/v/{n1}/statusnotiz", {"text": "eigen"})
ok("Statusnotiz: den Text setzt nicht die meldende Person", st == 400, st)
st, b, _ = post(HANNA, f"/v/{n1}/statusnotiz", {"text": "Wir prüfen noch ({schritt})."})
S.process_tick(T0 + 3700 + 3700)
notes = [e for e in S.get(n1)["entries"] if e["data"].get("status_note")]
ok("Statusnotiz: der Text der Leitung statt der Vorlage", st == 303 and notes[-1]["text"] == "Wir prüfen noch (Rechtlich prüfen).",
   (st, notes[-1]["text"]))

# Chat mit zwei offenen Schritten -- ein zweiter Vorgang
n2 = new_case("para")
step(HANNA, n2, "erfassen", kunde="Chat")
RPC = {"n": 0}


def tool(who, name, args):
    RPC["n"] += 1
    st, b, _ = call("POST", "/mcp", who, json.dumps({"jsonrpc": "2.0", "id": RPC["n"], "method": "tools/call",
                                                     "params": {"name": name, "arguments": args}}),
                    "application/json")
    res = json.loads(b)["result"]
    t = res["content"][0]["text"]
    try:
        return res.get("isError"), json.loads(t)
    except ValueError:
        return res.get("isError"), t


err, f = tool(HANNA, "step_form", {"number": n2})
ok("Chat: step_form nennt beide offenen Schritte, zeigt den ersten",
   not err and f["step"]["id"] == "recht" and [x["id"] for x in f["open_steps"]] == ["recht", "technik"], f)
err, f = tool(HANNA, "step_form", {"number": n2, "step": "technik"})
ok("Chat: step wählt den zweiten mit seinen Feldern", not err and f["step"]["id"] == "technik"
   and [x["name"] for x in f["fields"]] == ["technik_ok"] and f["may_act"], f)
err, f = tool(HANNA, "step_complete", {"number": n2, "step": "technik", "values": {"technik_ok": True}})
ok("Chat: den zweiten erledigt, der erste bleibt", not err and list(proc(n2)["active"]) == ["recht"], (f, proc(n2)))
err, f = tool(HANNA, "step_complete", {"number": n2, "step": "recht", "values": {"recht_ok": True}})
p = proc(n2)
ok("Chat: der letzte Weg kommt an -> zusammengeführt -> Abschließen",
   not err and list(p["active"]) == ["abschluss"] and not p["joins"]
   and any(e["data"].get("event") == "joined" for e in S.get(n2)["entries"]), (f, p))
st, b, _ = step(HANNA, n2, "abschluss")
ok("parallel: am Ende geschlossen", st == 303 and S.get(n2)["status"] == "closed" and proc(n2)["done"]
   and proc(n2)["at"] == "ende", proc(n2))

# B: Fristen und Warten
n3 = new_case("fristen")
p = proc(n3)
a = p["active"]["pruefen"]
t_since = store._epoch(a["since"])
ok("Frist: der Schritt kennt seine Frist und seine Grenzfrist",
   store._epoch(a["due"]) - t_since == 3600 and store._epoch(a["timers"]["b_hart"]) - t_since == 7200, a)
ok("Takt: vor der Frist geschieht nichts", not [x for x in S.process_tick(t_since + 600) if x[0] == n3])
done = [x for x in S.process_tick(t_since + 3700) if x[0] == n3]
c = S.get(n3)
ok("Frist: überschritten -> ein interner Eintrag, der Schritt bleibt",
   done == [(n3, "overdue pruefen")] and proc(n3)["active"]["pruefen"].get("overdue")
   and any(e["data"].get("event") == "overdue" and e["internal"] for e in c["entries"]), done)
ok("Frist: nur einmal gemeldet", not [x for x in S.process_tick(t_since + 3800) if x[0] == n3])
st, b, _ = call("GET", f"/v/{n3}", HANNA)
ok("Frist: im Vorgang rot „überschritten“", st == 200 and "überschritten" in b and "Grenzfrist" in b, st)
view = S.process_view("fristen", 1, now=t_since + 3800)
ok("Prozessansicht: überfällig gezählt", view["steps"]["pruefen"]["late"] == 1, view["steps"])
done = [x for x in S.process_tick(t_since + 7300) if x[0] == n3]
p = proc(n3)
ok("Grenzereignis unterbrechend: Prüfen abgebrochen, Eskalation offen",
   done == [(n3, "timer b_hart")] and list(p["active"]) == ["eskalieren"], (done, p))
step(HANNA, n3, "eskalieren")
p = proc(n3)
ok("Eskalation erledigt -> Prüfen neu, mit neuen Fristen", list(p["active"]) == ["pruefen"]
   and not p["active"]["pruefen"].get("overdue"), p)
step(HANNA, n3, "pruefen")
p = proc(n3)
t_wait = store._epoch(p["active"]["warten"]["since"])
ok("Warten: der Vorgang wartet, bis die Zeit um ist", list(p["active"]) == ["warten"]
   and store._epoch(p["active"]["warten"]["until"]) - t_wait == 1800, p)
st, b, _ = step(HANNA, n3, "warten")
ok("Warten: erledigen kann man es nicht", st == 400 and "keine Aufgabe" in b, st)
ok("Warten: vorher bleibt es", not [x for x in S.process_tick(t_wait + 600) if x[0] == n3])
done = [x for x in S.process_tick(t_wait + 1900) if x[0] == n3]
p = proc(n3)
ok("Warten: danach weiter zur Nacharbeit", done == [(n3, "waited warten")] and list(p["active"]) == ["nach"], (done, p))
t_nach = store._epoch(p["active"]["nach"]["since"])
done = [x for x in S.process_tick(t_nach + 3700) if x[0] == n3]
p = proc(n3)
ok("Grenzereignis nicht unterbrechend: Erinnern dazu, Nacharbeit bleibt",
   done == [(n3, "timer b_weich")] and list(p["active"]) == ["nach", "erinnern"], (done, p))
ok("Grenzereignis: feuert nur einmal", not [x for x in S.process_tick(t_nach + 7400) if x[0] == n3])
step(HANNA, n3, "erinnern")
c = S.get(n3)
ok("ein Weg endet, der Vorgang bleibt offen", c["status"] != "closed" and list(proc(n3)["active"]) == ["nach"]
   and any(e["data"].get("event") == "branch_ended" for e in c["entries"]), c["status"])
step(HANNA, n3, "nach")
ok("der letzte Weg endet -> Prozess beendet, Vorgang geschlossen", S.get(n3)["status"] == "closed", proc(n3))

# Wiedervorlage
n4 = new_case("fristen")
today = time.strftime("%Y-%m-%d", time.gmtime())
st, b, _ = post(OTTO, f"/v/{n4}/wiedervorlage", {"date": today})
ok("Wiedervorlage: nicht die meldende Person", st == 400, st)
st, b, _ = post(HANNA, f"/v/{n4}/wiedervorlage", {"date": "morgen"})
ok("Wiedervorlage: ein Datum, sonst abgelehnt", st == 400 and "JJJJ-MM-TT" in b, st)
st, b, _ = post(HANNA, f"/v/{n4}/wiedervorlage", {"date": today, "text": "Kunde anrufen"})
ok("Wiedervorlage: gesetzt, im Verlauf intern", st == 303 and S.get(n4)["resubmit"] == today
   and any(e["type"] == "resubmit" and e["internal"] for e in S.get(n4)["entries"]), st)
done = [x for x in S.process_tick() if x[0] == n4]
ok("Wiedervorlage: der Takt meldet sie am Tag fällig", (n4, "resubmit") in done, done)
ok("Wiedervorlage: nur einmal", (n4, "resubmit") not in S.process_tick())
st, b, _ = call("GET", "/?view=resubmit", HANNA)
ok("Liste: „Wiedervorlage fällig“ zeigt den Vorgang mit Abzeichen",
   st == 200 and f"/v/{n4}" in b and f"/v/{n1}'" not in b and "Wiedervorlage</span>" in b, st)
st, b, _ = call("GET", "/", HANNA)
ok("Liste: Schnellzugriff „Wiedervorlage fällig (1)“", "Wiedervorlage fällig (1)" in b)
ok("Prozessansicht: Wiedervorlage bis heute", [r["number"] for r in S.process_view("fristen", 1)["resubmit"]] == [n4])
st, b, _ = call("GET", f"/v/{n4}", HANNA)
ok("Vorgang: Wiedervorlage im Verlauf und als fällig", st == 200 and "Wiedervorlage fällig" in b
   and "Kunde anrufen" in b, st)
post(HANNA, f"/v/{n4}/wiedervorlage", {"date": ""})
ok("Wiedervorlage: entfernt", S.get(n4)["resubmit"] == "")

# Ereignisse (RFC-0127): an den Mandanten, dünn
ev = events()
types = {e["type"].split(".")[3] for e in ev}
ok("Ereignisse: gestartet, erledigt, Frist, Ende -- je mit Vorgang, Prozess, Version, Schritt",
   {"stepstarted", "stepcompleted", "stepoverdue", "processended"} <= types
   and all(set(e["data"]) >= {"case", "process", "version", "step", "name"} for e in ev)
   and all("oaapto" not in e for e in ev), types)
ok("Ereignisse: überfällig genau einmal für n3", len([e for e in events("stepoverdue") if e["data"]["case"] == n3]) == 1)
man = open(os.path.join(HERE, "oaap-app.yaml"), encoding="utf-8").read()
ok("Ereignisse: jeder Typ steht im Manifest mit Schema",
   all(f"app.vorgaenge.process.{k}.v1" in man for k in S.PROCESS_EVENTS)
   and os.path.exists(os.path.join(HERE, "events", "process-step.json")))
sch = json.load(open(os.path.join(HERE, "events", "process-step.json"), encoding="utf-8"))
ok("Ereignisse: das Schema nimmt jedes gesendete Feld", all(set(e["data"]) <= set(sch["properties"]) for e in ev),
   [sorted(set(e["data"]) - set(sch["properties"])) for e in ev])

# ein Vorgang aus 0.29 (nur at) läuft weiter
n5 = new_case("fristen")
with S.lock, S.db:
    t = json.loads(S.db.execute("SELECT tech FROM cases WHERE number=?", (n5,)).fetchone()["tech"])
    a = t["process"].pop("active")["pruefen"]
    t["process"].pop("joins", None)
    S.db.execute("UPDATE cases SET tech=? WHERE number=?", (json.dumps(t), n5))
st, b, _ = step(HANNA, n5, "pruefen")
ok("alter Stand (nur at): der Schritt lässt sich abschließen", st == 303 and list(proc(n5)["active"]) == ["warten"], (st, b[-300:]))

srv.shutdown()
print(f"\n{'OK' if not fails else 'FEHLER'}: {fails} fehlgeschlagen")
sys.exit(1 if fails else 0)
