"""Prozesse im Vorgang (RFC-0152 Stufe 1) gegen einen echten Server im Test.

    python3 apps/vorgaenge/test_prozess.py

Der Leser (prozess.py) allein, dann der ganze Weg über HTTP: hochladen,
einen Vorgang mit Prozess anlegen, Aufgaben mit Formular, eine Entscheidung
mit Regel, eine ohne (die Leitung), zurück in eine frühere Aufgabe, Ende.
Die Kopfzeilen des Gateways setzt der Test.
"""
import json
import os
import re
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
DATA = tempfile.mkdtemp(prefix="vorgaenge-prozess-")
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
        print(f"      {str(detail)[:500]}")


HEADER = ('<?xml version="1.0" encoding="UTF-8"?>\n'
          '<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" '
          'xmlns:oaap="urn:oaap:bpmn:1" id="d" targetNamespace="urn:x">\n')

# Angebot: erfassen -> Regel (Betrag) -> prüfen (Rolle aus der Bahn) -> Leitung
# (freigeben | zurück an erfassen) -> Ende
MODEL = HEADER + """
<bpmn:process id="Angebot_Pruefung" name="Angebotsprüfung">
 <bpmn:extensionElements>
  <oaap:field name="kunde" type="text" max="120" label="Kunde" description="wer anfragt"/>
  <oaap:field name="betrag" type="number" label="Betrag (EUR)"/>
  <oaap:field name="einheit" type="unit" label="Einheit"/>
  <oaap:field name="freigabe" type="choice" choices="ja nein" label="Freigabe"/>
  <oaap:field name="dringend" type="yesno" label="dringend"/>
  <oaap:field name="begruendung" type="text" max="2000" label="Begründung"/>
 </bpmn:extensionElements>
 <bpmn:laneSet id="ls">
  <bpmn:lane id="l_v" oaap:role="sales"><bpmn:flowNodeRef>erfassen</bpmn:flowNodeRef></bpmn:lane>
  <bpmn:lane id="l_p" oaap:role="offer-review"><bpmn:flowNodeRef>pruefen</bpmn:flowNodeRef></bpmn:lane>
 </bpmn:laneSet>
 <bpmn:startEvent id="start" name="Anfrage"/>
 <bpmn:userTask id="erfassen" name="Angebot erfassen" oaap:writes="kunde betrag einheit dringend"
   oaap:requires="kunde betrag" oaap:prompt="Kunde und Betrag eintragen." oaap:deadline="P1D"/>
 <bpmn:exclusiveGateway id="gw_betrag" name="Prüfung nötig?" oaap:rule="betrag &gt; 5000 or dringend = &quot;X&quot;"/>
 <bpmn:userTask id="pruefen" name="Angebot prüfen" oaap:writes="freigabe begruendung" oaap:requires="freigabe"/>
 <bpmn:boundaryEvent id="frist" name="2 Tage" attachedToRef="pruefen" cancelActivity="false">
  <bpmn:timerEventDefinition><bpmn:timeDuration>P2D</bpmn:timeDuration></bpmn:timerEventDefinition>
 </bpmn:boundaryEvent>
 <bpmn:userTask id="erinnern" name="Leitung erinnern" oaap:role="lead"/>
 <bpmn:endEvent id="ende_erinnert" name="erinnert"/>
 <bpmn:exclusiveGateway id="gw_leitung" name="Freigeben?" oaap:question="Angebot so freigeben?"/>
 <bpmn:endEvent id="ende" name="Angebot fertig"/>
 <bpmn:sequenceFlow id="f1" sourceRef="start" targetRef="erfassen"/>
 <bpmn:sequenceFlow id="f2" sourceRef="erfassen" targetRef="gw_betrag"/>
 <bpmn:sequenceFlow id="f_ja" sourceRef="gw_betrag" targetRef="pruefen" oaap:option="ja"/>
 <bpmn:sequenceFlow id="f_nein" sourceRef="gw_betrag" targetRef="ende" oaap:option="nein"/>
 <bpmn:sequenceFlow id="f3" sourceRef="pruefen" targetRef="gw_leitung"/>
 <bpmn:sequenceFlow id="f_frei" sourceRef="gw_leitung" targetRef="ende" oaap:option="freigeben"/>
 <bpmn:sequenceFlow id="f_zur" sourceRef="gw_leitung" targetRef="erfassen" oaap:option="zurück an den Vertrieb"/>
 <bpmn:sequenceFlow id="f_e1" sourceRef="frist" targetRef="erinnern"/>
 <bpmn:sequenceFlow id="f_e2" sourceRef="erinnern" targetRef="ende_erinnert"/>
</bpmn:process>
</bpmn:definitions>
"""


def variant(old, new):
    assert MODEL.count(old) == 1, old
    return MODEL.replace(old, new)


def refused(xml, *needles):
    try:
        prozess.parse(xml.encode())
    except prozess.ModelError as e:
        text = " | ".join(e.reasons)
        return all(n in text for n in needles), text
    return False, "angenommen"


# --- 1. Der Leser
m = prozess.parse(MODEL.encode())
ok("Leser: das Modell wird angenommen", m["start"] == "start" and len(m["steps"]) == 9, m.get("steps", {}).keys())
ok("Leser: Kennung aus der id des Prozesses", prozess.key_from(m) == "angebot-pruefung", prozess.key_from(m))
ok("Leser: Rolle der Aufgabe, sonst ihrer Bahn (F5)",
   m["steps"]["pruefen"]["role"] == "offer-review" and m["steps"]["erinnern"]["role"] == "lead",
   (m["steps"]["pruefen"]["role"], m["steps"]["erinnern"]["role"]))
ok("Leser: Feld mit Bezeichnung und Beschreibung",
   prozess.field(m, "kunde") == {"name": "kunde", "type": "text", "label": "Kunde",
                                 "description": "wer anfragt", "max": 120}, prozess.field(m, "kunde"))
for label, xml, needles in [
    ("DOCTYPE", MODEL.replace("<bpmn:definitions", '<!DOCTYPE x [<!ENTITY a "b">]>\n<bpmn:definitions', 1),
     ["DOCTYPE"]),
    ("Skript", variant('<bpmn:endEvent id="ende" name="Angebot fertig"/>',
                       '<bpmn:endEvent id="ende" name="Angebot fertig"/><bpmn:scriptTask id="sk"/>'),
     ["sk: scriptTask"]),
    ("Regel mit Aufruf", variant('betrag &gt; 5000 or', 'len(kunde) &gt; 5000 or'), ["Regel"]),
    ("Regel ohne ja/nein", variant('oaap:option="nein"', 'oaap:option="no"'), ["genau die Ausgänge ja und nein"]),
    ("Bedingungsausdruck am Fluss",
     variant('<bpmn:sequenceFlow id="f3" sourceRef="pruefen" targetRef="gw_leitung"/>',
             '<bpmn:sequenceFlow id="f3" sourceRef="pruefen" targetRef="gw_leitung">'
             '<bpmn:conditionExpression>x</bpmn:conditionExpression></bpmn:sequenceFlow>'),
     ["f3: Bedingungsausdruck"]),
    ("paralleles Gateway mit Optionen (0.30.0: es läuft, aber ohne Optionen)", variant('<bpmn:exclusiveGateway id="gw_leitung"', '<bpmn:parallelGateway id="gw_leitung"')
     .replace('name="Freigeben?" oaap:question="Angebot so freigeben?"/>', 'name="x"/>'), ["keine Optionen"]),
    ("Start mit Zeitgeber nur mit timeCycle oder timeDate (0.31.0)",
     variant('<bpmn:startEvent id="start" name="Anfrage"/>',
             '<bpmn:startEvent id="start"><bpmn:timerEventDefinition><bpmn:timeDuration>P1D'
             '</bpmn:timeDuration></bpmn:timerEventDefinition></bpmn:startEvent>'), ["timeCycle oder timeDate"]),
    ("zwei Starts", variant('<bpmn:startEvent id="start" name="Anfrage"/>',
                            '<bpmn:startEvent id="start" name="Anfrage"/><bpmn:startEvent id="s2"/>'
                            '<bpmn:sequenceFlow id="fs2" sourceRef="s2" targetRef="erfassen"/>'), ["genau ein Start"]),
    ("Sackgasse", variant('<bpmn:sequenceFlow id="f_e2" sourceRef="erinnern" targetRef="ende_erinnert"/>', ''),
     ["erinnern: führt nirgendwohin"]),
    ("Verzweigung ohne Gateway", variant('<bpmn:sequenceFlow id="f1" sourceRef="start" targetRef="erfassen"/>',
                                         '<bpmn:sequenceFlow id="f1" sourceRef="start" targetRef="erfassen"/>'
                                         '<bpmn:sequenceFlow id="f1b" sourceRef="erfassen" targetRef="ende"/>'),
     ["erfassen: 2 Ausgänge ohne Gateway"]),
    ("unbekanntes Feld", variant('oaap:writes="freigabe begruendung"', 'oaap:writes="freigabe rabatt"'), ["'rabatt'"]),
    ("Frist keine ISO-Dauer", variant('oaap:deadline="P1D"', 'oaap:deadline="1 Tag"'), ["ISO-Dauer"]),
    ("unbekannter Feldtyp", variant('type="unit"', 'type="geld"'), ["Typ 'geld'"]),
    ("kein BPMN", "<x/>", ["kein BPMN"]),
    ("kaputtes XML", MODEL[:-30], ["kein lesbares XML"]),
]:
    good, text = refused(xml, *needles)
    ok(f"Leser lehnt ab: {label}", good, text)

ok("Regel: and bindet stärker als or",
   prozess.eval_rule(prozess.parse_rule('betrag > 1 and kunde = "a" or dringend = "X"', {"betrag", "kunde", "dringend"}),
                     {"betrag": "0", "dringend": "X"}) is True)
ok("Regel: Zahlen als Zahlen (900 < 5000, nicht als Text)",
   prozess.eval_rule([["betrag", ">", "5000"]], {"betrag": "900"}) is False)
ok("Regel: leeres Feld ist leerer Text", prozess.eval_rule([["kunde", "!=", ""]], {}) is False)
vals, errs = prozess.check_values(m, {"kunde": "A", "betrag": "zwölf", "freigabe": "ja"}, ["kunde", "betrag"])
ok("Werte: geprüft wie am Tor (Zahl, Feld außerhalb des Schritts)",
   vals == {"kunde": "A"} and any("betrag" in e for e in errs) and any("freigabe" in e for e in errs), (vals, errs))


# --- 2. Über HTTP
class FakeAuthz:
    url = "http://fake"

    def grants(self, uid):
        return []


app.STORE = store.Store(os.path.join(DATA, "t.db"))
app.AUTHZ = FakeAuthz()
S = app.STORE
srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"
ORIGIN = {"Origin": f"http://127.0.0.1:{srv.server_port}"}


def user(uid, roles="user"):
    return {"X-OAAP-User-Id": uid, "X-OAAP-Roles": roles, "X-OAAP-Display-Name": uid}


ADMIN = user("u-admin", "user,tenant_admin")
HANDLER = user("u-hanna")
OTHER = user("u-otto")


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


def upload(xml, key="", who=ADMIN, origin=True):
    b = "----oaapgrenze"
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"key\"\r\n\r\n{key}\r\n"
            f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"m.bpmn\"\r\n"
            f"Content-Type: application/octet-stream\r\n\r\n").encode() + xml.encode() + f"\r\n--{b}--\r\n".encode()
    return call("POST", "/prozesse", {**who, **(ORIGIN if origin else {})}, body,
                f"multipart/form-data; boundary={b}")


def text(b):
    return b.decode("utf-8", "replace")


call("GET", "/", HANDLER)
call("GET", "/", OTHER)
S.add_queue("vertrieb", "Vertrieb")
S.set_member("vertrieb", "u-hanna", "handler", "u-admin")

st, b, h = upload(MODEL)
ok("hochladen: Mandanten-Admin, 303 auf die Seite des Prozesses (Version 1)",
   st == 303 and h.get("Location") == "/prozess/angebot-pruefung?m=neu", (st, h.get("Location"), text(b)[:300]))
st, b, h = upload(MODEL)
ok("hochladen: dasselbe Modell noch einmal ist keine neue Version",
   st == 303 and h.get("Location", "").endswith("?m=gleich") and len(S.process_versions("angebot-pruefung")) == 1,
   (st, h.get("Location")))
st, b, _ = upload(MODEL, who=HANDLER)
ok("hochladen: Bearbeiter/in darf nicht (403)", st == 403, st)
st, b, _ = upload(MODEL, origin=False)
ok("hochladen: ohne Origin abgelehnt (403)", st == 403, st)
st, b, _ = upload(variant('oaap:writes="freigabe begruendung"', 'oaap:writes="freigabe rabatt"'), key="schlecht")
ok("hochladen: Modell außerhalb der Teilmenge -> Seite mit Grund, nichts gespeichert",
   st == 200 and "rabatt" in text(b) and S.process("schlecht") is None, (st, text(b)[-600:]))
st, b, _ = upload(MODEL, key="Gross!")
ok("hochladen: ungültige Kennung abgelehnt", st == 200 and "Kennung" in text(b), st)

st, b, _ = call("GET", "/prozesse", HANDLER)
ok("Prozesse: Bearbeiter/in sieht die Liste, ohne Hochladen",
   st == 200 and "Angebotsprüfung" in text(b) and "multipart" not in text(b), st)
st, b, _ = call("GET", "/prozesse", OTHER)
ok("Prozesse: wer keinen Bereich bearbeitet, nicht (403)", st == 403, st)
st, b, _ = call("GET", "/prozess/angebot-pruefung", ADMIN)
ok("Prozess: Seite mit Feldern, Schritten, Rolle aus der Bahn, Regel, Frist-Hinweis",
   st == 200 and all(x in text(b) for x in ("Betrag (EUR)", "offer-review", "betrag &gt; 5000", "Frist P1D")), st)
st, b, h = call("GET", "/prozess/angebot-pruefung/1.bpmn", ADMIN)
ok("Prozess: die Datei der Version kommt unverändert zurück",
   st == 200 and b == MODEL.encode() and "attachment" in h.get("Content-Disposition", ""), st)


def new_case(proc="angebot-pruefung", who=OTHER):
    st, b, h = call("POST", "/neu", {**who, **ORIGIN},
                    {"kind": "internal", "queue": "vertrieb", "title": "Angebot Müller", "body": "Bitte prüfen.",
                     "process": proc})
    return st, h.get("Location", "").rsplit("/", 1)[-1], b


st, num, b = new_case()
ok("anlegen: ein Vorgang mit Prozess", st == 303 and num.startswith("V-"), (st, text(b)[:300]))
c = S.get(num)
ok("anlegen: steht an der ersten Aufgabe, Unterart = Kennung, leerer Kontext",
   c["tech"]["process"]["at"] == "erfassen" and c["tech"]["subkind"] == "angebot-pruefung"
   and c["tech"]["context"] == {} and c["tech"]["process"]["version"] == 1, c["tech"])
st, b, _ = call("GET", f"/v/{num}", HANDLER)
ok("Vorgang: Bearbeiter/in sieht den Prozess mit Formular und Pflichtstern",
   st == 200 and "Angebot erfassen" in text(b) and "Kunde *" in text(b) and "/schritt" in text(b), st)
st, b, _ = call("GET", f"/v/{num}", OTHER)
ok("Vorgang: die meldende Person sieht den Prozess nicht", st == 200 and "id=prozess" not in text(b), st)


def step(who, num, data):
    return call("POST", f"/v/{num}/schritt", {**who, **ORIGIN}, data)


st, b, _ = step(OTHER, num, {"_step": "erfassen", "_done": "1", "kunde": "Müller"})
ok("Schritt: die Meldende, die nicht bearbeitet, darf nicht", st == 400 and "Bearbeitenden" in text(b), (st, text(b)[-300:]))
st, b, _ = step(HANDLER, num, {"_step": "erfassen", "_done": "1", "kunde": "Müller GmbH"})
c = S.get(num)
ok("Schritt: abschließen ohne Pflichtfeld -> abgelehnt, Eingetragenes gespeichert",
   st == 400 and "Betrag (EUR)" in text(b) and c["tech"]["context"].get("kunde") == "Müller GmbH"
   and c["tech"]["process"]["at"] == "erfassen", (st, c["tech"]))
st, b, _ = step(HANDLER, num, {"_step": "erfassen", "_done": "1", "betrag": "12a"})
ok("Schritt: falscher Typ -> abgelehnt", st == 400 and "eine Zahl" in text(b), st)
st, b, _ = step(HANDLER, num, {"_step": "erfassen", "_done": "1", "freigabe": "ja", "betrag": "900"})
ok("Schritt: Feld außerhalb von writes -> abgelehnt", st == 400 and "freigabe" in text(b), st)
st, b, _ = step(HANDLER, num, {"_step": "erfassen", "_done": "1", "betrag": "9000", "einheit": "HH"})
c = S.get(num)
ok("Schritt: abgeschlossen; Regel 9000 > 5000 -> ja -> prüfen",
   st == 303 and c["tech"]["process"]["at"] == "pruefen", (st, c["tech"]["process"]))
ok("Schritt: wer abschließt, arbeitet -- der Vorgang ist in Arbeit", c["status"] == "in_progress", c["status"])
ok("Schritt: Nein beim Ja/Nein-Feld ist eine Antwort (leer gespeichert)",
   c["tech"]["context"].get("dringend") == "", c["tech"]["context"])
types = [e["type"] for e in c["entries"]]
rule = [e for e in c["entries"] if e["type"] == "decision"]
ok("Verlauf: Schritt, Kontext, Regel-Entscheidung als interne Einträge",
   {"step", "context", "decision"} <= set(types) and rule and rule[0]["data"]["by"] == "rule"
   and rule[0]["data"]["option"] == "ja" and all(e["internal"] for e in c["entries"] if e["type"] in ("step", "context", "decision")),
   types)
ctx_entries = [e for e in c["entries"] if e["type"] == "context"]
ok("Verlauf: jede Kontextänderung mit alt und neu",
   ctx_entries[-1]["data"]["changes"].get("betrag") == ["", "9000"], ctx_entries[-1]["data"])
st, b, _ = step(HANDLER, num, {"_step": "erfassen", "_done": "1", "kunde": "Spät"})
ok("Schritt: altes Formular (der Vorgang ist weiter) -> abgelehnt", st == 400 and "inzwischen weiter" in text(b), st)
st, b, _ = step(HANDLER, num, {"_step": "pruefen", "_done": "0", "begruendung": "erst Rückfrage"})
c = S.get(num)
ok("Schritt: nur speichern bleibt am Schritt", st == 303 and c["tech"]["process"]["at"] == "pruefen"
   and c["tech"]["context"]["begruendung"] == "erst Rückfrage", c["tech"])
st, b, _ = step(HANDLER, num, {"_step": "pruefen", "_done": "1", "freigabe": "vielleicht"})
ok("Schritt: Auswahl außerhalb der Liste -> abgelehnt", st == 400 and "ja|nein" in text(b), st)
st, b, _ = step(HANDLER, num, {"_step": "pruefen", "_done": "1", "freigabe": "nein"})
c = S.get(num)
ok("Schritt: geprüft -> Entscheidung ohne Regel wartet auf die Leitung",
   c["tech"]["process"]["at"] == "gw_leitung", c["tech"]["process"])
st, b, _ = call("GET", f"/v/{num}", HANDLER)
ok("Vorgang: die Leitung sieht Frage und beide Optionen",
   "Angebot so freigeben?" in text(b) and "zurück an den Vertrieb" in text(b) and "/entscheiden" in text(b), st)


def decide(who, num, option, reason, step_id="gw_leitung"):
    return call("POST", f"/v/{num}/entscheiden", {**who, **ORIGIN},
                {"_step": step_id, "option": option, "text": reason})


st, b, _ = decide(HANDLER, num, "freigeben", "")
ok("Entscheidung: ohne Begründung abgelehnt", st == 400 and "Begründung" in text(b), st)
st, b, _ = decide(HANDLER, num, "später", "weil")
ok("Entscheidung: unbekannte Option abgelehnt", st == 400 and "Option" in text(b), st)
S.set_role(S.get(num), "responsible", "u-admin", "u-admin", "u-admin")
st, b, _ = decide(HANDLER, num, "freigeben", "passt")
ok("Entscheidung: mit verantwortlicher Person entscheidet nur sie (Bearbeiter/in nicht)",
   st == 400 and "Leitung" in text(b), st)
st, b, _ = decide(ADMIN, num, "zurück an den Vertrieb", "Betrag fehlt die Mehrwertsteuer")
c = S.get(num)
lead = [e for e in c["entries"] if e["type"] == "decision" and e["data"]["by"] == "lead"]
ok("Entscheidung: die Leitung schickt zurück -> wieder bei erfassen, Grund im Verlauf",
   st == 303 and c["tech"]["process"]["at"] == "erfassen" and lead
   and lead[0]["text"] == "Betrag fehlt die Mehrwertsteuer", (st, c["tech"]["process"]))
st, b, _ = call("POST", f"/v/{num}/feld", {**HANDLER, **ORIGIN}, {"name": "kunde", "value": "X", "text": "Tippfehler"})
ok("Berichtigen: nicht die Leitung -> abgelehnt", st == 400, st)
st, b, _ = call("POST", f"/v/{num}/feld", {**ADMIN, **ORIGIN}, {"name": "kunde", "value": "Müller AG", "text": ""})
ok("Berichtigen: ohne Grund abgelehnt", st == 400 and "Grund" in text(b), st)
st, b, _ = call("POST", f"/v/{num}/feld", {**ADMIN, **ORIGIN}, {"name": "kunde", "value": "Müller AG", "text": "Firmenname"})
c = S.get(num)
corr = [e for e in c["entries"] if e["type"] == "context" and e["text"] == "Firmenname"]
ok("Berichtigen: die Leitung, mit Grund, alt und neu im Verlauf",
   st == 303 and c["tech"]["context"]["kunde"] == "Müller AG"
   and corr and corr[0]["data"]["changes"]["kunde"] == ["Müller GmbH", "Müller AG"], (st, c["tech"]["context"]))
st, b, _ = step(HANDLER, num, {"_step": "erfassen", "_done": "1", "betrag": "4000"})
c = S.get(num)
ok("Ende: Regel 4000 -> nein -> Ende; Vorgang geschlossen, Prozess beendet",
   st == 303 and c["tech"]["process"]["at"] == "ende" and c["tech"]["process"]["done"]
   and c["status"] == "closed", (st, c["status"], c["tech"]["process"]))
closing = [e for e in c["entries"] if e["type"] == "status"]
ok("Ende: der Statuswechsel nennt den Prozess", closing and closing[-1]["data"].get("by") == "process"
   and closing[-1]["data"]["to"] == "closed", closing)
st, b, _ = step(HANDLER, num, {"_step": "ende", "_done": "1"})
ok("Ende: danach kein Schritt mehr", st == 400 and "beendet" in text(b), st)

# Versionen: ein laufender Vorgang bleibt auf seiner
st, num2, _ = new_case()
v2 = variant('label="Kunde"', 'label="Kundin oder Kunde"')
st, b, h = upload(v2, key="angebot-pruefung")
ok("Version 2: neue Version derselben Kennung", st == 303 and S.process("angebot-pruefung")["version"] == 2, st)
st, num3, _ = new_case()
ok("Version 2: der laufende Vorgang bleibt auf 1, der neue nimmt 2",
   S.get(num2)["tech"]["process"]["version"] == 1 and S.get(num3)["tech"]["process"]["version"] == 2)
st, b, _ = call("GET", f"/v/{num2}", HANDLER)
ok("Version 2: das Formular des alten Vorgangs zeigt die Felder seiner Version",
   "Kunde *" in text(b) and "Kundin oder Kunde" not in text(b), st)
counts = S.process_steps("angebot-pruefung", 1)
ok("Prozessansicht (Anfang): offene Vorgänge je Schritt", counts.get("erfassen") == 1, counts)
st, b, _ = call("GET", "/prozesse", ADMIN)
ok("Prozesse: Version 2 von 2, zwei offene Vorgänge", "2 von 2" in text(b) and re.search(r"<td>2</td></tr>", text(b)), st)

st, num4, _ = new_case(proc="")
ok("ohne Prozess: ein Vorgang wie bisher", "process" not in S.get(num4)["tech"], S.get(num4)["tech"])
st, _, _ = new_case(proc="gibt-es-nicht")
ok("unbekannter Prozess: abgelehnt", st == 400, st)
st, b, _ = call("GET", "/neu", OTHER)
ok("Neuer Vorgang (V23): der Prozess als Karte", "href='/neu?prozess=angebot-pruefung'" in text(b)
   and "<span class=t>Angebotsprüfung</span>" in text(b), st)

# --- 0.27.0 (RFC-0152 §8): dasselbe Formular im Chat (MCP-Tür)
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


RPC["n"] += 1
st, b, _ = call("POST", "/mcp", HANDLER, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}), "application/json")
tl = {t["name"]: t for t in json.loads(b)["result"]["tools"]}
ok("Chat: step_form und step_complete an der Tür, step_form mit Ansicht",
   "step_form" in tl and "step_complete" in tl
   and tl["step_form"]["_meta"]["ui"]["resourceUri"] == "ui://vorgaenge/step", sorted(tl))
st, b, _ = call("POST", "/mcp", HANDLER, json.dumps({"jsonrpc": "2.0", "id": 2, "method": "resources/read",
                                                     "params": {"uri": "ui://vorgaenge/step"}}), "application/json")
view = json.loads(b)["result"]["contents"][0]
ok("Chat: die Ansicht des Formulars als mcp-app, setzt nichts als HTML ein",
   view["mimeType"] == "text/html;profile=mcp-app" and "step_complete" in view["text"]
   and "innerHTML" not in view["text"], view["mimeType"])

err, f = tool(HANDLER, "step_form", {"number": num3})
names = [x["name"] for x in f.get("fields", [])] if isinstance(f, dict) else []
ok("Chat: step_form zeigt Schritt, Felder mit Pflicht, Hilfetext und Werten",
   not err and f["step"]["id"] == "erfassen" and f["may_act"] is True and names == ["kunde", "betrag", "einheit", "dringend"]
   and f["fields"][0]["required"] and f["fields"][0]["label"] == "Kundin oder Kunde"
   and f["fields"][0]["description"] == "wer anfragt" and f["fields"][3]["value"] is None
   and f["process"]["version"] == 2, f)
err, f = tool(OTHER, "step_form", {"number": num3})
ok("Chat: die meldende Person sieht den Prozess nicht", err and "Bearbeitenden" in f, f)
err, g = tool(HANDLER, "get_case", {"number": num3})
ok("Chat: get_case nennt Bearbeitenden den laufenden Schritt", not err and g["process"]["step"] == "Angebot erfassen"
   and g["process"]["form"] == "step_form", g.get("process"))
err, g = tool(OTHER, "get_case", {"number": num3})
ok("Chat: ... der meldenden Person nicht", not err and "process" not in g, g)
err, f = tool(OTHER, "step_complete", {"number": num3, "step": "erfassen", "values": {"kunde": "X"}})
ok("Chat: step_complete der meldenden Person abgelehnt", err, f)

err, f = tool(HANDLER, "step_complete", {"number": num3, "step": "erfassen", "values": {"kunde": "Chat GmbH"}})
c = S.get(num3)
ok("Chat: Pflichtfeld fehlt -> Fehler mit Feldnamen, Eingetragenes gespeichert",
   err and "Betrag (EUR)" in f and c["tech"]["context"].get("kunde") == "Chat GmbH"
   and c["tech"]["process"]["at"] == "erfassen", (f, c["tech"]))
ok("Chat: ein nicht genanntes Ja/Nein bleibt offen (nicht „nein“)", "dringend" not in c["tech"]["context"], c["tech"]["context"])
err, f = tool(HANDLER, "step_complete", {"number": num3, "step": "erfassen", "values": {"betrag": "viel"}})
ok("Chat: falscher Typ -> dieselbe Prüfung wie die Seite", err and "eine Zahl" in f, f)
err, f = tool(HANDLER, "step_complete", {"number": num3, "step": "erfassen", "values": {"freigabe": "ja"}})
ok("Chat: Feld außerhalb des Schritts abgelehnt", err and "freigabe" in f, f)
err, f = tool(HANDLER, "step_complete", {"number": num3, "step": "erfassen", "values": {"betrag": 7000},
                                         "complete": False})
ok("Chat: complete=false speichert nur (Zahl als JSON-Zahl)", not err and f["step"]["id"] == "erfassen"
   and S.get(num3)["tech"]["context"]["betrag"] == "7000", f)
err, f = tool(HANDLER, "step_complete", {"number": num3, "step": "erfassen", "values": {"dringend": False}})
c = S.get(num3)
ok("Chat: abgeschlossen; Regel 7000 > 5000 -> prüfen; in Arbeit; Nein gespeichert",
   not err and f["done"] and f["step"]["id"] == "pruefen" and c["status"] == "in_progress"
   and c["tech"]["context"]["dringend"] == "", (f, c["status"]))
err, f = tool(HANDLER, "step_complete", {"number": num3, "step": "erfassen", "values": {"kunde": "spät"}})
ok("Chat: alter Schritt -> „inzwischen weiter“", err and "inzwischen weiter" in f, f)
err, f = tool(HANDLER, "step_complete", {"number": num3, "values": {"kunde": "x"}})
ok("Chat: ohne step -> sagt, dass step fehlt", err and "step fehlt" in f and "inzwischen" not in f, f)
err, f = tool(HANDLER, "step_complete", {"number": num3, "step": "gibtsnicht"})
ok("Chat: unbekannter Schritt -> „gibt es nicht“", err and "gibt es in diesem Prozess nicht" in f, f)
err, f = tool(HANDLER, "step_complete", {"number": num3, "step": "pruefen",
                                         "values": {"freigabe": "ja", "begruendung": "passt"}})
ok("Chat: Entscheidung der Leitung zeigt Frage und Optionen",
   not err and f["step"]["kind"] == "decision" and f["options"] == ["freigeben", "zurück an den Vertrieb"]
   and f["may_act"] is True, f)
err, f = tool(HANDLER, "step_complete", {"number": num3, "step": "gw_leitung", "option": "freigeben"})
ok("Chat: Entscheidung ohne Begründung abgelehnt", err and "Begründung" in f, f)
err, f = tool(HANDLER, "step_complete", {"number": num3, "step": "gw_leitung", "option": "freigeben",
                                         "reason": "Preis stimmt"})
c = S.get(num3)
lead = [e for e in c["entries"] if e["type"] == "decision" and e["data"].get("by") == "lead"]
ok("Chat: entschieden -> Ende, Vorgang geschlossen, Begründung im Verlauf",
   not err and f.get("ended") and c["status"] == "closed" and lead and lead[0]["text"] == "Preis stimmt", (f, c["status"]))
err, f = tool(HANDLER, "step_form", {"number": num4})
ok("Chat: ein Vorgang ohne Prozess hat kein Formular", err and "keinem Prozess" in f, f)

# --- 0.32.0 (V23): two keys, one BPMN name -- the selection told them apart only by
# name and version, so the same process seemed to be listed twice
st, b, _ = call("GET", "/neu", OTHER)
ok("V23: ein Name nur einmal -> Karte ohne Kennung",
   "<span class=t>Angebotsprüfung</span>" in text(b) and "angebot-pruefung," not in text(b), st)
ok("V23: erst die Karten, keine Art; „Etwas melden“ als eigene Karte",
   "name=kind" not in text(b) and "href='/neu?prozess=-'" in text(b), st)
st, b, _ = call("GET", "/neu?prozess=-", OTHER)
ok("V23: „Etwas melden“ fragt die Art, ohne Prozess", "name=kind" in text(b) and "name=process" not in text(b), st)
st, b, h = upload(MODEL, key="angebot-zwei")
ok("V23: dasselbe Modell unter zweiter Kennung veröffentlicht", st == 303, (st, h.get("Location")))
st, b, _ = call("GET", "/neu", OTHER)
opts = re.findall(r"href='/neu\?prozess=(angebot-[a-z]+)'><span class=t>([^<]*)</span>", text(b))
ok("V23: gleicher Name -> beide Einträge mit Kennung, keine zwei gleichen Texte",
   len(opts) == 2 and len({t for _, t in opts}) == 2
   and ("angebot-zwei", "Angebotsprüfung (angebot-zwei, Version 1)") in opts
   and ("angebot-pruefung", "Angebotsprüfung (angebot-pruefung, Version 2)") in opts, opts)
ok("V23: processes() liefert je Kennung genau eine Zeile",
   sorted(x["key"] for x in S.processes()) == sorted(set(x["key"] for x in S.processes())), S.processes())
st, b, _ = call("GET", "/prozess/angebot-zwei", ADMIN)
ok("V23: Seite des Prozesses warnt vor dem gleichen Namen", "angebot-pruefung" in text(b)
   and "heißt genauso" in text(b), st)
st, b, h = call("POST", "/neu", {**OTHER, **ORIGIN},
                {"kind": "bug", "queue": "vertrieb", "title": "Mit Prozess", "body": "",
                 "process": "angebot-zwei"})
nm = h.get("Location", "").rsplit("/", 1)[-1]
ok("V23: mit Prozess ist die Art egal -> intern", st == 303 and S.get(nm)["kind"] == "internal",
   (st, text(b)[:300]))
st, b, h = call("POST", "/neu", {**OTHER, **ORIGIN},
                {"queue": "vertrieb", "title": "Ohne Art", "body": "", "process": "angebot-zwei"})
ok("V23: mit Prozess darf die Art fehlen", st == 303, (st, text(b)[:300]))
st, b, h = call("POST", "/neu", {**OTHER, **ORIGIN}, {"queue": "vertrieb", "title": "Ohne alles", "body": ""})
ok("V23: ohne Prozess und ohne Art weiter abgelehnt", st == 400, st)

srv.shutdown()
print(f"\n{'OK' if not fails else 'FEHLER'}: {fails} fehlgeschlagen")
sys.exit(1 if fails else 0)
