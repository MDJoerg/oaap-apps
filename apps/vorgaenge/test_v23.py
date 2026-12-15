"""V23 (Vorprüfung 15.12., 0.33.0): Vorgänge mit Prozess, wie der Entwurf es zeigte.

    python3 apps/vorgaenge/test_v23.py

„Neuer Vorgang“ zeigt Prozesse als Karten; die Karte führt zu einem Formular mit
den Feldern des ersten Schritts; „Absenden“ schließt ihn, wenn die Person ihn
erledigen darf. Die Seite des Vorgangs beginnt mit Schrittleiste und „Ihre Aufgabe
jetzt“ oder „Wartet auf …“; Gesamtablauf (BPMN), Zeitverlauf und Angaben sind
zugeklappt. Die meldende Person, die nicht bearbeitet, sieht den Prozess nicht.
"""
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
DATA = tempfile.mkdtemp(prefix="vorgaenge-v23-")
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


MODEL = """<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:oaap="urn:oaap:bpmn:1" id="d" targetNamespace="urn:x">
<bpmn:process id="Angebot" name="Angebot prüfen lassen">
 <bpmn:documentation>Ein Angebot erfassen;
   ab 5.000 € prüft die Angebotsprüfung.</bpmn:documentation>
 <bpmn:extensionElements>
  <oaap:field name="kunde" type="text" max="120" label="Kunde" description="wer anfragt"/>
  <oaap:field name="betrag" type="number" label="Betrag (EUR)"/>
  <oaap:field name="freigabe" type="choice" choices="ja nein" label="Freigabe"/>
 </bpmn:extensionElements>
 <bpmn:laneSet id="ls">
  <bpmn:lane id="l_p" oaap:role="offer-review"><bpmn:flowNodeRef>pruefen</bpmn:flowNodeRef></bpmn:lane>
 </bpmn:laneSet>
 <bpmn:startEvent id="start" name="Anfrage"/>
 <bpmn:userTask id="erfassen" name="Angebot erfassen" oaap:role="sales" oaap:writes="kunde betrag" oaap:requires="kunde betrag"/>
 <bpmn:exclusiveGateway id="gw" name="Prüfung nötig?" oaap:rule="betrag &gt; 5000"/>
 <bpmn:userTask id="pruefen" name="Angebot prüfen" oaap:writes="freigabe" oaap:requires="freigabe"/>
 <bpmn:exclusiveGateway id="gw_l" name="Freigeben?" oaap:question="Angebot so freigeben?"/>
 <bpmn:endEvent id="ende" name="Angebot fertig"/>
 <bpmn:sequenceFlow id="f1" sourceRef="start" targetRef="erfassen"/>
 <bpmn:sequenceFlow id="f2" sourceRef="erfassen" targetRef="gw"/>
 <bpmn:sequenceFlow id="f_ja" sourceRef="gw" targetRef="pruefen" oaap:option="ja"/>
 <bpmn:sequenceFlow id="f_nein" sourceRef="gw" targetRef="ende" oaap:option="nein"/>
 <bpmn:sequenceFlow id="f3" sourceRef="pruefen" targetRef="gw_l"/>
 <bpmn:sequenceFlow id="f_frei" sourceRef="gw_l" targetRef="ende" oaap:option="freigeben"/>
 <bpmn:sequenceFlow id="f_zur" sourceRef="gw_l" targetRef="erfassen" oaap:option="zurück"/>
</bpmn:process>
</bpmn:definitions>
"""

# --- 1. Der Leser
m = prozess.parse(MODEL.encode())
ok("Leser: documentation des Prozesses als Beschreibung, Leerraum gefaltet",
   m["description"] == "Ein Angebot erfassen; ab 5.000 € prüft die Angebotsprüfung.", m["description"])
ok("Leser: ohne documentation leer", prozess.parse(re.sub(r"<bpmn:documentation>.*?</bpmn:documentation>", "",
                                                          MODEL, flags=re.S).encode())["description"] == "")
ok("Leser: erster Schritt nach dem Start", (prozess.first_task(m) or {}).get("id") == "erfassen")
ok("Leser: Rollen der Aufgaben je einmal", prozess.roles(m) == ["sales", "offer-review"], prozess.roles(m))
ok("Schrittleiste: erledigt, jetzt, Fertig",
   prozess.bar(m, ["erfassen"], ["pruefen"], False)
   == [("Angebot erfassen", "done"), ("Angebot prüfen", "now"), ("Fertig", "todo")],
   prozess.bar(m, ["erfassen"], ["pruefen"], False))
ok("Schrittleiste: zurück an erfassen -> erfassen einmal als erledigt, dann jetzt nicht doppelt",
   prozess.bar(m, ["erfassen", "pruefen", "gw_l"], ["erfassen"], False)
   == [("Angebot erfassen", "done"), ("Angebot prüfen", "done"), ("Freigeben?", "done"), ("Fertig", "todo")])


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
ORIGIN = {"Origin": BASE}


def user(uid, roles="user"):
    return {"X-OAAP-User-Id": uid, "X-OAAP-Roles": roles, "X-OAAP-Display-Name": uid}


ADMIN = user("u-admin", "user,tenant_admin")
HANNA = user("u-hanna")      # bearbeitet den Bereich Vertrieb
OTTO = user("u-otto")        # meldet nur


def call(method, path, headers=None, body=None, ctype=None):
    h = dict(headers or {})
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else urllib.parse.urlencode(body).encode()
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


def upload(xml):
    b = "----oaapgrenze"
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"key\"\r\n\r\n\r\n"
            f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"m.bpmn\"\r\n"
            f"Content-Type: application/octet-stream\r\n\r\n").encode() + xml.encode() + f"\r\n--{b}--\r\n".encode()
    return call("POST", "/prozesse", {**ADMIN, **ORIGIN}, body, f"multipart/form-data; boundary={b}")


def new(who, **f):
    st, b, h = call("POST", "/neu", {**who, **ORIGIN}, {"process": "angebot", "queue": "vertrieb", **f})
    return st, h.get("Location", ""), b


call("GET", "/", HANNA)
call("GET", "/", OTTO)
S.add_queue("vertrieb", "Vertrieb")
S.add_queue("einkauf", "Einkauf")
S.set_member("vertrieb", "u-hanna", "handler", "u-admin")

st, b, h = upload(MODEL)
ok("hochladen", st == 303, (st, b[-400:]))

st, b, _ = call("GET", "/neu", OTTO)
ok("Neuer Vorgang: „Was möchten Sie tun?“ mit Karte, Beschreibung, Schritten und Rollen",
   st == 200 and "Was möchten Sie tun?" in b and "href='/neu?prozess=angebot'" in b
   and "ab 5.000 € prüft die Angebotsprüfung." in b and "3 Schritte · sales, offer-review" in b, st)
ok("Neuer Vorgang: „Etwas melden“ ohne Prozess als eigene Karte, keine Art auf der ersten Seite",
   "href='/neu?prozess=-'" in b and "name=kind" not in b)

TIMER = MODEL.replace('<bpmn:startEvent id="start" name="Anfrage"/>',
                      '<bpmn:startEvent id="start" name="Jeden Tag" oaap:queue="vertrieb" oaap:title="Täglich">'
                      '<bpmn:timerEventDefinition><bpmn:timeCycle>R/P1D</bpmn:timeCycle>'
                      '</bpmn:timerEventDefinition></bpmn:startEvent>').replace(
    'id="Angebot" name="Angebot prüfen lassen"', 'id="Taeglich" name="Täglich"')
st, b, h = upload(TIMER)
ok("hochladen: ein Prozess mit Zeitgeber-Start", st == 303, (st, b[-400:]))
st, b, _ = call("GET", "/neu", OTTO)
ok("Karten: ein Prozess, den ein Zeitgeber startet, steht nicht da", "prozess=taeglich" not in b, st)
st, b, _ = call("GET", "/neu?prozess=taeglich", OTTO)
ok("… und sein Formular sagt, dass ihn ein Zeitgeber startet", "startet ein Zeitgeber" in b and "name=title" not in b, st)

st, b, _ = call("GET", "/neu?prozess=angebot", OTTO)
ok("Formular: Titel, Felder des ersten Schritts mit Stern und Hilfe, Bereich, keine Art",
   st == 200 and "name=title" in b and "name='f_kunde'" in b and "name='f_betrag'" in b
   and "Kunde *" in b and "wer anfragt" in b and "name=queue" in b and "name=kind" not in b
   and "name='f_freigabe'" not in b, st)
ok("Formular: Schrittleiste mit dem ersten Schritt jetzt",
   "<li class=now aria-current=step>Angebot erfassen</li>" in b and "<li class=todo>Fertig</li>" in b)
ok("Formular: Absenden und Entwurf", "name=_done value=1" in b and "Als Entwurf speichern" in b)
st, b, _ = call("GET", "/neu?prozess=gibt-es-nicht", OTTO)
ok("Formular: unbekannter Prozess -> 404", st == 404, st)

# Hanna bearbeitet Vertrieb: Absenden schließt den ersten Schritt
st, loc, b = new(HANNA, title="Angebot Müller", f_kunde="Müller GmbH", f_betrag="7400", _done="1")
n1 = loc.rsplit("/", 1)[-1]
c = S.get(n1)
ok("Absenden (darf den Schritt): Felder gespeichert, erster Schritt erledigt, weiter an prüfen",
   st == 303 and c["tech"]["context"] == {"kunde": "Müller GmbH", "betrag": "7400"}
   and c["tech"]["process"]["at"] == "pruefen", (st, b[:300], c and c["tech"]))
ok("Absenden: im Verlauf „Angaben beim Anlegen“",
   any(e["type"] == "context" and "Angaben beim Anlegen" in (e["text"] or "") for e in c["entries"]),
   [(e["type"], e["text"]) for e in c["entries"]])

# Pflichtfeld fehlt
st, loc, b = new(HANNA, title="Ohne Betrag", f_kunde="Meier", _done="1")
n2 = loc.split("?")[0].rsplit("/", 1)[-1]
c = S.get(n2)
ok("Absenden ohne Pflichtfeld: angelegt, Schritt offen, Hinweis an der Adresse",
   st == 303 and "?m=" in loc and "Betrag" in urllib.parse.unquote(loc) and c["tech"]["process"]["at"] == "erfassen"
   and c["tech"]["context"].get("kunde") == "Meier", (st, loc))
st, b, _ = call("GET", urllib.parse.urlparse(loc).path + "?" + urllib.parse.urlparse(loc).query, HANNA)
ok("… und die Seite zeigt den Hinweis über der Aufgabe", "Zum Abschließen fehlen noch" in b, b[:300])

# Entwurf
st, loc, b = new(HANNA, title="Entwurf", f_kunde="X", f_betrag="10", _done="0")
c = S.get(loc.rsplit("/", 1)[-1])
ok("Als Entwurf: Felder gespeichert, Schritt bleibt offen",
   st == 303 and c["tech"]["process"]["at"] == "erfassen" and c["tech"]["context"]["betrag"] == "10", c["tech"])

# Otto meldet nur: darf den Schritt nicht -- die Angaben bleiben, der Schritt wartet
st, loc, b = new(OTTO, title="Von Otto", f_kunde="Otto KG", f_betrag="900", _done="1")
n3 = loc.rsplit("/", 1)[-1]
c = S.get(n3)
ok("Absenden ohne Recht am Schritt: Angaben gespeichert, Schritt wartet auf die Bearbeitenden",
   st == 303 and c["tech"]["process"]["at"] == "erfassen" and c["tech"]["context"]["kunde"] == "Otto KG", (st, c["tech"]))

# Feld außerhalb des ersten Schritts, falscher Typ
st, loc, b = new(HANNA, title="Schmuggel", f_freigabe="ja", _done="1")
ok("Feld außerhalb des ersten Schritts -> abgelehnt", st == 400 and "freigabe" in b, (st, b[-300:]))
st, loc, b = new(HANNA, title="Typ", f_betrag="viel", _done="1")
ok("falscher Typ -> abgelehnt", st == 400 and "eine Zahl" in b, (st, b[-300:]))

# Ohne Prozess wie bisher
st, b, h = call("POST", "/neu", {**OTTO, **ORIGIN}, {"kind": "bug", "queue": "vertrieb", "title": "Fehler", "body": "x"})
ok("Etwas melden: ohne Prozess wie bisher", st == 303 and "process" not in S.get(h["Location"].rsplit("/", 1)[-1])["tech"])

# --- 3. Die Seite des Vorgangs
st, b, _ = call("GET", f"/v/{n3}", HANNA)
ok("Seite: Hanna ist dran -> „Ihre Aufgabe jetzt“ mit Formular, Schrittleiste vorn",
   st == 200 and "Ihre Aufgabe jetzt" in b and f"action='/v/{n3}/schritt'" in b
   and b.index("class=stepbar") < b.index("Ihre Aufgabe jetzt") < b.index("Weitere Möglichkeiten"), st)
ok("Seite: Zeitverlauf und Angaben zugeklappt (ohne Diagramm-Lage kein Bild)",
   "Gesamtablauf" not in b.split("Ihre Aufgabe jetzt")[0]
   and re.search(r"<details><summary>Zeitverlauf \(\d+\)</summary>", b) and "<details><summary>Angaben (" in b, st)
ok("Zeitverlauf: angelegt, Angaben beim Anlegen, der Schritt", "angelegt" in b and "Angaben: Kunde, Betrag (EUR)" in b
   and "Angebot erfassen" in b)

st, b, _ = call("GET", f"/v/{n3}", OTTO)
ok("Seite: die meldende Person sieht keinen Prozess, nur dass sie nichts tun muss",
   st == 200 and "Sie müssen nichts tun" in b and "class=stepbar" not in b and "id=prozess" not in b
   and "Gesamtablauf" not in b, st)

# n1 steht an „prüfen“ (Rolle offer-review, ohne Einheit: die Bearbeitenden des Bereichs)
st, b, _ = call("GET", f"/v/{n1}", HANNA)
ok("Schrittleiste: erfassen erledigt, prüfen jetzt",
   "<li class=done>Angebot erfassen</li>" in b and "<li class=now aria-current=step>Angebot prüfen</li>" in b, st)
S.set_member("einkauf", "u-hanna", "handler", "u-admin")
ERNA = user("u-erna")
call("GET", "/", ERNA)
S.set_member("vertrieb", "u-erna", "handler", "u-admin")
st, b, _ = call("POST", f"/v/{n1}/rolle", {**ADMIN, **ORIGIN}, {"role": "assignee", "uid": "u-hanna"})
st, b, _ = call("GET", f"/v/{n1}", HANNA)
ok("zugewiesen: Hanna ist dran", "Ihre Aufgabe jetzt" in b, st)

# Prüfen, entscheiden, fertig
st, b, _ = call("POST", f"/v/{n1}/schritt", {**HANNA, **ORIGIN}, {"_step": "pruefen", "_done": "1", "freigabe": "ja"})
st, b, _ = call("GET", f"/v/{n1}", HANNA)
ok("Entscheidung der Leitung als Aufgabe mit der Frage als Überschrift",
   "Ihre Aufgabe jetzt" in b and "Angebot so freigeben?" in b and f"action='/v/{n1}/entscheiden'" in b, st)
st, b, _ = call("POST", f"/v/{n1}/entscheiden", {**HANNA, **ORIGIN},
                {"_step": "gw_l", "option": "freigeben", "text": "Preis passt zur Kalkulation."})
st, b, _ = call("GET", f"/v/{n1}", HANNA)
ok("Erledigt: Ergebnis mit Option, Person und Begründung; Fertig abgehakt",
   "Erledigt: Angebot fertig" in b and "freigeben – von u-hanna" in b and "Preis passt zur Kalkulation." in b
   and "<li class=done>Fertig</li>" in b and "Ihre Aufgabe jetzt" not in b, st)

# Wartet auf: an der Entscheidung ist die Leitung dran -- mit einer verantwortlichen
# Person ist das nur sie; Erna bearbeitet den Bereich auch, wartet aber
st, loc, _ = new(HANNA, title="Für die Leitung", f_kunde="Y", f_betrag="9000", _done="1")
n5 = loc.rsplit("/", 1)[-1]
call("POST", f"/v/{n5}/schritt", {**HANNA, **ORIGIN}, {"_step": "pruefen", "_done": "1", "freigabe": "nein"})
st, b, _ = call("POST", f"/v/{n5}/rolle", {**ADMIN, **ORIGIN}, {"role": "responsible", "uid": "u-hanna"})
ok("verantwortlich gesetzt", S.get(n5)["responsible"] == "u-hanna", (st, b[-300:]))
st, b, _ = call("GET", f"/v/{n5}", ERNA)
ok("Erna: „Wartet auf: die Leitung des Vorgangs“, kein Formular, Hinweis „nichts tun“",
   st == 200 and "Wartet auf: die Leitung des Vorgangs" in b and f"/v/{n5}/entscheiden" not in b
   and "Sie müssen hier nichts tun" in b, st)
st, b, _ = call("GET", f"/v/{n5}", HANNA)
ok("Hanna (verantwortlich): die Entscheidung ist ihre Aufgabe", "Ihre Aufgabe jetzt" in b, st)

srv.shutdown()
print(f"\n{'OK' if not fails else 'FEHLER'}: {fails} fehlgeschlagen")
sys.exit(1 if fails else 0)
