"""RFC-0152 Stufe 5 (0.31.0) gegen einen echten Server im Test.

    python3 apps/vorgaenge/test_stufe5.py

Aufruf und Kind-Vorgänge (§7): das Kind entsteht im Bereich des Aufrufs mit den
übergebenen Feldern, der Eltern-Vorgang wartet, das Ergebnis (Abschlusstext und
Felder) kommt zurück, und es geht weiter -- mit Prozess im Kind und ohne. Service-
Aufgaben (§6.5) über eine Destination: der Takt ruft, Fehler werden wiederholt, am
Ende entscheidet die Leitung. Start mit Zeitgeber und Start mit Nachricht (ein Tor).
Den Dienst und die Zeit ersetzt der Test; die Kopfzeilen des Gateways setzt er selbst.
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
DATA = tempfile.mkdtemp(prefix="vorgaenge-stufe5-")
os.environ["VORGAENGE_DATA_DIR"] = DATA

import app  # noqa: E402
import gates  # noqa: E402
import prozess  # noqa: E402
import store  # noqa: E402

fails = 0


def ok(label, cond, detail=""):
    global fails
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}")
    if not cond and detail:
        print(f"      {str(detail)[:700]}")


HEADER = ('<?xml version="1.0" encoding="UTF-8"?>\n'
          '<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" '
          'xmlns:oaap="urn:oaap:bpmn:1" id="d" targetNamespace="urn:x">\n')


def model(pid, name, body, fields="", attrs=""):
    return (HEADER + f'<bpmn:process id="{pid}" name="{name}"{attrs}>'
            + (f"<bpmn:extensionElements>{fields}</bpmn:extensionElements>" if fields else "")
            + body + "</bpmn:process></bpmn:definitions>")


def chain(*ids):
    """Flüsse f1..fn entlang der ids."""
    return "".join(f'<bpmn:sequenceFlow id="f{i}" sourceRef="{a}" targetRef="{b}"/>'
                   for i, (a, b) in enumerate(zip(ids, ids[1:]), 1))


F = ('<oaap:field name="kunde" type="text" label="Kunde"/>'
     '<oaap:field name="betrag" type="number" label="Betrag"/>'
     '<oaap:field name="ergebnis" type="text" label="Ergebnis der Prüfung"/>'
     '<oaap:field name="geprueft" type="yesno" label="geprüft"/>'
     '<oaap:field name="preis" type="number" label="Preis"/>')

# Kind: die Prüfung im Bereich Technik
KIND = model("pruefung", "Prüfung", '<bpmn:startEvent id="s"/>'
             '<bpmn:userTask id="pruefen" name="Prüfen" oaap:writes="ergebnis geprueft" oaap:requires="ergebnis"/>'
             '<bpmn:endEvent id="e" name="geprüft"/>' + chain("s", "pruefen", "e"),
             '<oaap:field name="betrag" type="number" label="Betrag"/>'
             '<oaap:field name="ergebnis" type="text" label="Ergebnis"/>'
             '<oaap:field name="geprueft" type="yesno" label="geprüft"/>')
# Eltern: erfassen -> Prüfung als Kind -> Preis vom Dienst -> Klären ohne Prozess -> Ende
ELTERN = model("bestellung", "Bestellung", '<bpmn:startEvent id="s"/>'
               '<bpmn:userTask id="erfassen" name="Erfassen" oaap:writes="kunde betrag" oaap:requires="kunde betrag"/>'
               '<bpmn:callActivity id="pruefen_lassen" name="Prüfen lassen" calledElement="pruefung" '
               'oaap:queue="technik" oaap:passes="betrag kunde" oaap:returns="ergebnis geprueft"/>'
               '<bpmn:serviceTask id="preis" name="Preis holen" oaap:destination="preise" oaap:path="/preis" '
               'oaap:reads="betrag" oaap:writes="preis"/>'
               '<bpmn:callActivity id="klaeren" name="Liefertermin klären" oaap:queue="technik" '
               'oaap:title="Liefertermin" oaap:passes="kunde"/>'
               '<bpmn:endEvent id="e" name="bestellt"/>' + chain("s", "erfassen", "pruefen_lassen", "preis", "klaeren", "e"),
               F)
DIENST = model("dienst", "Nur ein Dienst", '<bpmn:startEvent id="s"/>'
               '<bpmn:serviceTask id="preis" name="Preis holen" oaap:destination="preise" oaap:path="/preis" '
               'oaap:writes="preis"/><bpmn:endEvent id="e"/>' + chain("s", "preis", "e"), F)
LEER = model("leer", "Leer", '<bpmn:startEvent id="s"/><bpmn:endEvent id="e"/>' + chain("s", "e"))
SOFORT = model("sofort", "Sofort", '<bpmn:startEvent id="s"/><bpmn:callActivity id="k" name="Kind" calledElement="leer"/>'
               '<bpmn:userTask id="danach" name="Danach"/><bpmn:endEvent id="e"/>' + chain("s", "k", "danach", "e"))
REK = model("rekursiv", "Rekursiv", '<bpmn:startEvent id="s"/><bpmn:callActivity id="k" name="Noch einmal" '
            'calledElement="rekursiv"/><bpmn:endEvent id="e"/>' + chain("s", "k", "e"))
TAEGLICH = model("taeglich", "Tagesprüfung", '<bpmn:startEvent id="s" oaap:queue="technik" oaap:title="Tagesprüfung">'
                 '<bpmn:timerEventDefinition><bpmn:timeCycle>R/2026-01-01T07:00:00Z/P1D</bpmn:timeCycle>'
                 '</bpmn:timerEventDefinition></bpmn:startEvent><bpmn:userTask id="t" name="Sichten"/>'
                 '<bpmn:endEvent id="e"/>' + chain("s", "t", "e"))
TOR = model("sap-support", "SAP-Meldung", '<bpmn:startEvent id="s" oaap:writes="system" oaap:requires="system">'
            '<bpmn:messageEventDefinition/></bpmn:startEvent><bpmn:userTask id="t" name="Sichten"/>'
            '<bpmn:endEvent id="e"/>' + chain("s", "t", "e"),
            '<oaap:field name="system" type="text" label="System"/>')


def refused(xml, *words):
    try:
        prozess.parse(xml)
        return False, "angenommen"
    except prozess.ModelError as e:
        why = "; ".join(e.reasons)
        return all(w in why for w in words), why


# --- 1. Der Leser
for name, xml in (("Kind", KIND), ("Eltern", ELTERN), ("Dienst", DIENST), ("Zeitgeber", TAEGLICH), ("Tor", TOR)):
    try:
        prozess.parse(xml)
        ok(f"Leser nimmt an: {name}", True)
    except prozess.ModelError as e:
        ok(f"Leser nimmt an: {name}", False, e.reasons)
m = prozess.parse(ELTERN)
c1 = m["steps"]["pruefen_lassen"]
ok("Leser: Aufruf mit Prozess, Bereich, übergeben, zurück",
   (c1["kind"], c1["process"], c1["queue"], c1["passes"], c1["returns"])
   == ("call", "pruefung", "technik", ["betrag", "kunde"], ["ergebnis", "geprueft"]), c1)
sv = m["steps"]["preis"]
ok("Leser: Service mit Destination, Pfad, liest, schreibt",
   (sv["kind"], sv["destination"], sv["path"], sv["reads"], sv["writes"]) == ("service", "preise", "/preis", ["betrag"], ["preis"]), sv)
tm = prozess.parse(TAEGLICH)
ok("Leser: Start mit Zeitgeber -- täglich ab einem Zeitpunkt, Bereich",
   prozess.start_trigger(tm) == "timer" and tm["steps"]["s"]["every"] == 86400
   and tm["steps"]["s"]["first"] == "2026-01-01T07:00:00Z" and tm["steps"]["s"]["queue"] == "technik")
ok("Leser: Start mit Nachricht", prozess.start_trigger(prozess.parse(TOR)) == "message")


def v(xml, a, b):
    assert a in xml, a
    return xml.replace(a, b)


for label, xml, words in (
        ("Service ohne Destination", v(DIENST, ' oaap:destination="preise"', ""), ["oaap:destination"]),
        ("Service mit .. im Pfad", v(DIENST, 'oaap:path="/preis"', 'oaap:path="/../x"'), ["oaap:path"]),
        ("Service liest ein unbekanntes Feld", v(DIENST, 'oaap:writes="preis"', 'oaap:writes="preis" oaap:reads="gibtsnicht"'),
         ["unbekannte Feld"]),
        ("Aufruf ohne Prozess mit returns", v(ELTERN, 'oaap:passes="kunde"/>', 'oaap:passes="kunde" oaap:returns="preis"/>'),
         ["oaap:returns braucht calledElement"]),
        ("Aufruf mit ungültigem calledElement", v(ELTERN, 'calledElement="pruefung"', 'calledElement="Prüfung X"'),
         ["calledElement"]),
        ("Aufruf übergibt ein unbekanntes Feld", v(ELTERN, 'oaap:passes="betrag kunde"', 'oaap:passes="betrag x"'),
         ["unbekannte Feld"]),
        ("Frist an einem Aufruf", v(ELTERN, '<bpmn:endEvent id="e" name="bestellt"/>',
                                    '<bpmn:endEvent id="e" name="bestellt"/><bpmn:boundaryEvent id="b" attachedToRef="klaeren">'
                                    '<bpmn:timerEventDefinition><bpmn:timeDuration>P1D</bpmn:timeDuration>'
                                    '</bpmn:timerEventDefinition></bpmn:boundaryEvent><bpmn:endEvent id="e2"/>'
                                    '<bpmn:sequenceFlow id="fb" sourceRef="b" targetRef="e2"/>'), ["hängt an einer Aufgabe"]),
        ("Zeitgeber öfter als stündlich", v(TAEGLICH, "R/2026-01-01T07:00:00Z/P1D", "R/PT5M"), ["PT1H"]),
        ("Zeitgeber mit Anzahl der Wiederholungen", v(TAEGLICH, "R/2026-01-01T07:00:00Z/P1D", "R3/PT1H"), ["timeCycle"]),
        ("Zeitgeber mit Beginn ohne Zone", v(TAEGLICH, "2026-01-01T07:00:00Z", "2026-01-01T07:00:00"), ["UTC"]),
        ("Zeitgeber-Start mit ungültigem Bereich", v(TAEGLICH, 'oaap:queue="technik"', 'oaap:queue="Technik HH"'), ["oaap:queue"]),
        ("öffentlicher Start mit Zeitgeber", v(TAEGLICH, 'oaap:title="Tagesprüfung"', 'oaap:title="Tagesprüfung" oaap:public="true"'),
         ["öffentliches Startformular"])):
    good, why = refused(xml, *words)
    ok(f"Leser lehnt ab: {label}", good, why)
d = prozess.parse(DIENST)
pic = prozess.svg(m, {"box": (0, 0, 400, 100), "shapes": {"pruefen_lassen": (0, 0, 100, 80), "preis": (150, 0, 100, 80)},
                      "edges": {}}, now=["preis"])
ok("Diagramm: Aufruf mit dickem Rand, Service mit Zahnrad",
   "class='bpmn-call ' data-step='pruefen_lassen'" in pic and "stroke-width='3.5'" in pic and "⚙" in pic, pic[:400])


# --- 2. Über HTTP und den Store
class FakeAuthz:
    url = "http://fake"

    def grants(self, uid):
        return []


app.STORE = store.Store(os.path.join(DATA, "t.db"), events=True)
app.AUTHZ = FakeAuthz()
S = app.STORE
CALLS = []
ANSWER = {"next": (True, {"fields": {"preis": 123.5}, "text": "aus der Preisliste"})}


def fake_call(url, doc):
    CALLS.append((url, doc))
    return ANSWER["next"]


S.service_call = fake_call
S.destination_url = lambda name: "http://dienst.test/" if name == "preise" else None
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
for k, xml in (("pruefung", KIND), ("bestellung", ELTERN), ("dienst", DIENST), ("leer", LEER), ("sofort", SOFORT),
               ("rekursiv", REK)):
    S.publish_process(k, xml.encode(), "u-admin", "A")
ok("veröffentlicht: sechs Prozesse", len(S.processes()) == 6, [p["key"] for p in S.processes()])


def new_case(proc, queue="vertrieb"):
    st, b, h = post(OTTO, "/neu", {"kind": "internal", "queue": queue, "title": f"Fall {proc}", "body": "x",
                                   "process": proc})
    return h.get("Location", "").rsplit("/", 1)[-1], st, b


def proc(num):
    return S.get(num)["tech"]["process"]


def step(who, num, sid, **vals):
    return post(who, f"/v/{num}/schritt", {"_step": sid, "_done": "1", **vals})


def events(kind=None):
    out = [json.loads(r["doc"]) for r in S.event_outbox_due()]
    return [e for e in out if kind is None or e["type"] == f"app.vorgaenge.process.{kind}.v1"]


# A: Bestellung -- Kind mit Prozess, Dienst, Kind ohne Prozess
n1, st, _ = new_case("bestellung")
T0 = time.time()
st, b, _ = step(HANNA, n1, "erfassen", kunde="Müller GmbH", betrag="7000")
p = proc(n1)
c = S.get(n1)
ok("Aufruf: der Eltern-Vorgang wartet am Aufruf, ein Kind ist angelegt",
   st == 303 and list(p["active"]) == ["pruefen_lassen"] and len(c["children"]) == 1, (st, p, c["children"]))
k1 = c["children"][0]["number"]
k = S.get(k1)
ok("Kind: im Bereich des Aufrufs, Eltern gesetzt, meldet „Vorgang …“, nicht beglaubigt",
   k["queue"] == "technik" and k["parent"] == c["id"] and k["reporter"] == f"case:{n1}"
   and k["reporter_name"] == f"Vorgang {n1}" and k["parent_case"]["number"] == n1 and not k["source_instance"], k)
ok("Kind: eigener Prozess am ersten Schritt, die übergebenen Felder im Kontext",
   k["tech"]["process"]["key"] == "pruefung" and list(k["tech"]["process"]["active"]) == ["pruefen"]
   and k["tech"]["context"] == {"betrag": "7000"}, k["tech"])
ok("Kind: Betreff aus Schritt und Eltern, Text nennt Herkunft und Felder",
   k["title"] == f"Prüfen lassen: Fall bestellung" and f"Aus Vorgang {n1}" in k["body"]
   and "Betrag: 7000" in k["body"] and "Kunde: Müller GmbH" in k["body"], (k["title"], k["body"]))
ok("Kind: der Bereich des Eltern-Vorgangs beobachtet es", k["observers"] == ["vertrieb"], k["observers"])
ok("Eltern: Verlauf nennt das Kind",
   any(e["data"].get("event") == "child" and e["data"].get("child") == k1 for e in c["entries"]))
st, b, _ = call("GET", f"/v/{n1}", HANNA)
ok("Eltern-Seite: „Wartet auf den Kind-Vorgang“ mit Verweis, Kinder im Kopf",
   st == 200 and "Wartet auf den Kind-Vorgang" in b and f"/v/{k1}" in b and "Kind-Vorgänge:" in b, st)
st, b, _ = call("GET", f"/v/{k1}", XAVER)
ok("Kind-Seite (Technik): Teil von Vorgang mit Betreff, das Formular des Kinds",
   st == 200 and f"Teil von Vorgang <a href='/v/{n1}'>{n1}</a> „Fall bestellung“" in b
   and "Nach außen spricht nur dessen Leitung" in b and "name=ergebnis" in b.replace("'", ""), st)
st, b, _ = call("GET", f"/v/{k1}", HANNA)
ok("Kind-Seite (Vertrieb, beobachtet): sichtbar", st == 200 and "Teil von Vorgang" in b, st)
st, b, _ = step(HANNA, k1, "pruefen", ergebnis="x")
ok("Kind: den Schritt erledigt nicht, wer nur beobachtet", st == 400, st)
st, b, _ = step(XAVER, k1, "pruefen", ergebnis="passt, Lieferant bekannt", geprueft="X")
k = S.get(k1)
c = S.get(n1)
p = c["tech"]["process"]
ok("Kind fertig: sein Prozess endet, es ist geschlossen", st == 303 and k["status"] == "closed"
   and k["tech"]["process"]["done"], (st, k["status"]))
ok("Rückgabe: Felder im Kontext der Eltern, mit Eintrag „Ergebnis von …“",
   p["active"] and list(p["active"]) == ["preis"] and c["tech"]["context"].get("ergebnis") == "passt, Lieferant bekannt"
   and c["tech"]["context"].get("geprueft") == "X"
   and any(e["type"] == "context" and e["text"] == f"Ergebnis von {k1}" for e in c["entries"]), (p, c["tech"]["context"]))
ret = [e for e in c["entries"] if e["data"].get("event") == "returned"]
ok("Rückgabe: Abschlusstext des Kinds im Verlauf der Eltern",
   len(ret) == 1 and f"Kind-Vorgang {k1} abgeschlossen" in ret[0]["text"] and "am Ende „geprüft“" in ret[0]["text"]
   and ret[0]["data"]["fields"] == ["ergebnis", "geprueft"], ret)
ok("Ereignis: stepcompleted am Aufruf nennt das Kind",
   any(e["data"].get("child") == k1 and e["data"]["step"] == "pruefen_lassen" for e in events("stepcompleted")))

# Dienst
st, b, _ = call("GET", f"/v/{n1}", HANNA)
ok("Dienst: die Seite zeigt Destination und Versuch, die Leitung hat „erneut versuchen“",
   st == 200 and "Dienst <code>preise/preis</code>" in b and "Versuch 1" in b and "Erneut versuchen" in b, st)
did = S.process_tick(T0 + 5)
c = S.get(n1)
p = c["tech"]["process"]
ok("Dienst: der Takt ruft die Destination mit Pfad, nur die gelesenen Felder",
   len(CALLS) == 1 and CALLS[0][0] == "http://dienst.test/preis"
   and CALLS[0][1] == {"case": n1, "process": "bestellung", "version": 1, "step": "preis", "name": "Preis holen",
                       "fields": {"betrag": "7000"}}, CALLS)
ok("Dienst: die Antwort schreibt das Feld, der Text steht im Verlauf, weiter zum zweiten Aufruf",
   str(c["tech"]["context"].get("preis")) == "123.5" and list(p["active"]) == ["klaeren"]
   and any("Preis holen abgeschlossen: aus der Preisliste" == e["text"] for e in c["entries"])
   and (n1, "service ok") in did, (did, p))
k2 = [x for x in c["children"] if x["number"] != k1][0]["number"]
k = S.get(k2)
ok("Kind ohne Prozess: Betreff aus oaap:title, kein Prozess, Kunde im Text",
   k["title"] == "Liefertermin" and not k["tech"].get("process") and "Kunde: Müller GmbH" in k["body"]
   and "Betrag" not in k["body"], (k["title"], k["body"]))
st, b, _ = post(XAVER, f"/v/{k2}/status", {"status": "in_progress"})
st2, b, _ = post(XAVER, f"/v/{k2}/status", {"status": "answered", "text": "Liefertermin KW 3 bestätigt."})
k = S.get(k2)
c = S.get(n1)
ok("Kind beantwortet: schließt sich selbst (zurückgegeben)",
   st == 303 and st2 == 303 and k["status"] == "closed" and k["mark"] == "returned", (st, st2, k["status"], k["mark"]))
ok("Eltern: Antwort des Kinds im Verlauf, Prozess am Ende, Vorgang geschlossen",
   any(e["data"].get("event") == "returned" and "Liefertermin KW 3 bestätigt." in e["text"] for e in c["entries"])
   and c["tech"]["process"]["done"] and c["status"] == "closed", (c["status"], c["tech"]["process"]))
ok("Ereignisse: alle passen zum Schema (child, error, …)",
   all(set(e["data"]) <= {"case", "process", "version", "step", "name", "option", "by", "role", "child", "error"}
       for e in events()))

# B: Dienst scheitert -- Wiederholung, am Ende die Leitung
ANSWER["next"] = (False, "HTTP 500")
n2, st, _ = new_case("dienst")
CALLS.clear()
T1 = time.time()
S.process_tick(T1)
sv = proc(n2)["active"]["preis"]["service"]
ok("Fehler 1: wiederholt nach einer Minute", len(CALLS) == 1 and sv["tries"] == 1 and sv["error"] == "HTTP 500"
   and store._epoch(sv["next"]) >= int(T1) + 59, sv)
S.process_tick(T1 + 30)
ok("Fehler 1: vor der Zeit kein zweiter Ruf", len(CALLS) == 1)
for t in (T1 + 61, T1 + 61 + 301, T1 + 61 + 301 + 1801):
    S.process_tick(t)
sv = proc(n2)["active"]["preis"]["service"]
ok("nach vier Versuchen gescheitert, Ereignis stepfailed", len(CALLS) == 4 and sv.get("failed")
   and any(e["data"]["case"] == n2 and e["data"].get("error") == "HTTP 500" for e in events("stepfailed")), (len(CALLS), sv))
S.process_tick(T1 + 99999)
ok("gescheitert: der Takt ruft nicht mehr", len(CALLS) == 4)
st, b, _ = call("GET", f"/v/{n2}", HANNA)
ok("Seite: gescheitert, letzter Fehler, beide Wege der Leitung", "gescheitert" in b and "HTTP 500" in b
   and "Weiter ohne Dienst" in b, st)
st, b, _ = post(OTTO, f"/v/{n2}/dienst", {"_step": "preis", "_do": "retry"})
ok("erneut versuchen: nicht die meldende Person", st == 400, st)
ANSWER["next"] = (True, {"fields": {"preis": "teuer"}})
st, b, _ = post(HANNA, f"/v/{n2}/dienst", {"_step": "preis", "_do": "retry"})
S.process_tick(T1 + 100000)
sv = proc(n2)["active"]["preis"]["service"]
ok("erneut: Zählung neu; eine Antwort mit falschem Typ zählt als Fehler",
   st == 303 and len(CALLS) == 5 and sv["tries"] == 1 and "Antwort abgelehnt" in sv["error"], sv)
ANSWER["next"] = (True, {"text": "ohne Felder"})
S.process_tick(T1 + 100000 + 61)
sv = proc(n2)["active"]["preis"]["service"]
ok("eine Antwort ohne die Felder des Dienstes zählt als Fehler", sv["tries"] == 2 and "Preis fehlt" in sv["error"], sv)
st, b, _ = post(HANNA, f"/v/{n2}/dienst", {"_step": "preis", "_do": "skip", "text": ""})
ok("ohne Dienst weiter: nur mit Grund", st == 400 and "Grund" in b, st)
st, b, _ = post(HANNA, f"/v/{n2}/dienst", {"_step": "preis", "_do": "skip", "text": "Preis telefonisch geklärt"})
c = S.get(n2)
ok("ohne Dienst weiter: Eintrag mit Grund, Prozess am Ende", st == 303 and c["status"] == "closed"
   and any("ohne den Dienst weiter: Preis telefonisch geklärt" in e["text"] for e in c["entries"]), c["status"])
S.destination_url = lambda name: None
ANSWER["next"] = (True, {"fields": {"preis": 1}})
n3, st, _ = new_case("dienst")
n_before = len(CALLS)
S.process_tick(time.time())
sv = proc(n3)["active"]["preis"]["service"]
ok("Destination nicht zugeordnet: kein Ruf, ein Satz statt einer Adresse",
   len(CALLS) == n_before and "nicht zugeordnet" in sv["error"], sv)
S.destination_url = lambda name: "http://dienst.test" if name == "preise" else None
st, b, _ = post(HANNA, f"/v/{n3}/dienst", {"_step": "preis", "_do": "retry"})
S.process_tick(time.time())
ok("Adresse ohne Schrägstrich am Ende: Pfad sauber angehängt", CALLS[-1][0] == "http://dienst.test/preis"
   and S.get(n3)["status"] == "closed", CALLS[-1])

# C: ein Kind, das sofort endet; zu tiefe Schachtelung; Eltern endet vor dem Kind
n4, st, _ = new_case("sofort")
c = S.get(n4)
ok("Kind endet sofort: der Eltern-Vorgang ist gleich am nächsten Schritt",
   st == 303 and list(c["tech"]["process"]["active"]) == ["danach"] and len(c["children"]) == 1
   and c["children"][0]["status"] == "closed", (st, c["tech"]["process"], c["children"]))
before = len(S.listing(queues=("vertrieb", "eingang", "technik"), open_only=False))
n5, st, b = new_case("rekursiv")
after = len(S.listing(queues=("vertrieb", "eingang", "technik"), open_only=False))
ok("Aufruf ruft sich selbst: nach fünf Ebenen abgelehnt, nichts angelegt",
   st == 400 and "höchstens 5 Ebenen" in b and before == after, (st, b[-300:], before, after))
n6, st, _ = new_case("bestellung")
step(HANNA, n6, "erfassen", kunde="Abbruch AG", betrag="10")
k6 = S.get(n6)["children"][0]["number"]
st, b, _ = post(HANNA, f"/v/{n6}/status", {"status": "rejected", "text": "Kunde hat storniert."})
ok("Eltern abgelehnt: das offene Kind bekommt einen Hinweis, läuft weiter",
   st == 303 and S.get(k6)["status"] == "new"
   and any(f"übergeordnete Vorgang {n6} ist beendet" in e["text"] for e in S.get(k6)["entries"]), st)
step(XAVER, k6, "pruefen", ergebnis="egal")
ok("Kind danach fertig: kein Fehler, Hinweis „wartet nicht mehr“",
   S.get(k6)["status"] == "closed" and any("wartet nicht mehr" in e["text"] for e in S.get(k6)["entries"])
   and S.get(n6)["status"] == "rejected")

# D: Chat am Aufruf
n7, st, _ = new_case("bestellung")
step(HANNA, n7, "erfassen", kunde="Chat KG", betrag="5")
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


err, f = tool(HANNA, "step_form", {"number": n7})
ok("Chat: step_form am Aufruf nennt das Kind und dass das Ergebnis von selbst kommt",
   not err and f["step"]["kind"] == "call" and f["step"]["child"]["number"] == S.get(n7)["children"][0]["number"]
   and not f["may_act"] and "Kind-Vorgang" in f["note"], f)

# E: Start mit Zeitgeber
NOW = time.time()
S.publish_process("taeglich", TAEGLICH.encode(), "u-admin", "A")
plan = S.process_start("taeglich")
nxt = store._epoch(plan["next"])
ok("Zeitgeber: geplant um 07:00 UTC, in der Zukunft, höchstens einen Tag weg",
   plan["version"] == 1 and plan["next"].endswith("T07:00:00Z") and NOW < nxt <= NOW + 86400, plan)
st, b, _ = call("GET", "/prozess/taeglich", HANNA)
ok("Prozess-Seite: Start mit Zeitgeber, nächster Lauf", st == 200 and "Start mit Zeitgeber" in b
   and plan["next"][:16].replace("T", " ") in b, st)
did = S.process_tick(nxt - 10)
ok("Zeitgeber: vor der Zeit nichts", not any("started" in w for _, w in did), did)
did = S.process_tick(nxt + 5)
made = [n for n, w in did if w == "started taeglich"]
ok("Zeitgeber: zur Zeit genau ein Vorgang", len(made) == 1, did)
t = S.get(made[0])
ok("Zeitgeber-Vorgang: Bereich Technik, gemeldet vom Zeitgeber (app:), Prozess am ersten Schritt",
   t["queue"] == "technik" and t["reporter"] == "app:vorgaenge" and t["reporter_name"] == "Zeitgeber"
   and t["title"].startswith("Tagesprüfung (") and list(t["tech"]["process"]["active"]) == ["t"], t)
plan2 = S.process_start("taeglich")
ok("Zeitgeber: nächster Lauf einen Tag später, gezählt", store._epoch(plan2["next"]) == nxt + 86400
   and plan2["runs"] == 1, plan2)
did = S.process_tick(nxt + 65)
ok("Zeitgeber: im nächsten Takt kein zweiter", not any("started" in w for _, w in did), did)
did = S.process_tick(nxt + 86400 * 3 + 5)
ok("Zeitgeber: verpasste Läufe werden nicht nachgeholt (einer, nicht drei)",
   len([w for _, w in did if w == "started taeglich"]) == 1
   and store._epoch(S.process_start("taeglich")["next"]) == nxt + 86400 * 4, did)
S.publish_process("taeglich", v(TAEGLICH, '<bpmn:startEvent id="s" oaap:queue="technik" oaap:title="Tagesprüfung">'
                                          '<bpmn:timerEventDefinition><bpmn:timeCycle>R/2026-01-01T07:00:00Z/P1D'
                                          '</bpmn:timeCycle></bpmn:timerEventDefinition></bpmn:startEvent>',
                                '<bpmn:startEvent id="s"/>').encode(), "u-admin", "A")
ok("Zeitgeber: eine neue Version ohne Zeitgeber hält ihn an", S.process_start("taeglich") is None)
S.publish_process("einmal", v(TAEGLICH, "<bpmn:timeCycle>R/2026-01-01T07:00:00Z/P1D</bpmn:timeCycle>",
                              "<bpmn:timeDate>2026-01-01T07:00:00Z</bpmn:timeDate>").replace('id="taeglich"', 'id="einmal"')
                  .encode(), "u-admin", "A")
ok("Zeitgeber: ein einmaliger Start in der Vergangenheit wird nicht geplant", S.process_start("einmal") is None)
st, b = None, None
try:
    S.create(kind="internal", title="x", body="", reporter="u-otto", reporter_name="O", process="bestellung",
             start_via="timer")
    ok("Zeitgeber-Start nur für einen Prozess mit Zeitgeber", False)
except store.Refused as e:
    ok("Zeitgeber-Start nur für einen Prozess mit Zeitgeber", "Zeitgeber" in str(e), e)


# F: Start mit Nachricht -- eine Lieferung durch ein Tor
FIELDS = gates.check_fields(gates.DEFAULT_FIELDS)


def gate(proc_name, body):
    h = {"X-OAAP-User": "gate-sap-1", "X-OAAP-User-Id": "22222222-2222-4222-8222-222222222222",
         "X-OAAP-Roles": "user", "X-OAAP-Gate-Access": "gate-sap-1", "X-OAAP-Gate-Label": "SAP",
         "X-OAAP-Gate-Name": "sap", "X-OAAP-Gate-Tenant": "t-1",
         "X-OAAP-Gate-Process": gates.pack({"process": proc_name, "queue": "technik", "kind": "question"}),
         "X-OAAP-Gate-Fields": gates.pack(FIELDS), "X-OAAP-Source-Instance": "gate:sap",
         "X-OAAP-Source-App": "gate", "X-OAAP-Source-Version": "-", "X-OAAP-Source-Tenant": "t-1"}
    return call("POST", "/platform/cases/gate", h, json.dumps(body), "application/json")


st, b, _ = gate("sap-support", {"ref": "R-1", "title": "ME21N", "text": "geht nicht", "system": "A4H/001"})
ok("Tor ohne passenden Prozess: wie bisher ein Vorgang ohne Prozess", st == 201, (st, b))
g1 = S.get(json.loads(b)["number"])
ok("… ohne Prozess", not g1["tech"].get("process"), g1["tech"])
S.publish_process("sap-support", TOR.encode(), "u-admin", "A")
st, b, _ = gate("sap-support", {"ref": "R-2", "title": "ME21N", "text": "geht nicht", "system": "A4H/001"})
g2 = S.get(json.loads(b)["number"]) if st == 201 else {}
ok("Tor mit Prozess (Start mit Nachricht): der Vorgang startet ihn, das Feld im Kontext",
   st == 201 and g2["tech"]["process"]["key"] == "sap-support" and g2["tech"]["context"] == {"system": "A4H/001"}
   and list(g2["tech"]["process"]["active"]) == ["t"] and g2["queue"] == "technik", (st, b, g2.get("tech")))
ok("… der Eintrag nennt die Lieferung durch das Tor",
   any(e["type"] == "context" and e["text"] == "Lieferung durch das Tor" for e in g2.get("entries", ())))
st, b, _ = gate("sap-support", {"ref": "R-3", "title": "ME21N", "text": "ohne System"})
ok("Tor mit Prozess: fehlt ein Pflichtfeld des Starts, lehnt das Tor ab (422)", st == 422 and "System fehlt" in b, (st, b))
st, b, _ = call("GET", "/prozess/sap-support", HANNA)
ok("Prozess-Seite: Start mit Nachricht", st == 200 and "Start mit Nachricht" in b, st)

# Manifest
man = open(os.path.join(HERE, "oaap-app.yaml"), encoding="utf-8").read()
ok("Manifest: Destination dienst mit any, stepfailed mit Schema",
   "- name: dienst" in man and "any: true" in man and "app.vorgaenge.process.stepfailed.v1" in man)

print()
print("ALLE PASS" if not fails else f"FEHLER: {fails} fehlgeschlagen")
sys.exit(1 if fails else 0)
