"""Das Startformular für Webseiten (RFC-0152 Stufe 3, §8, D9) gegen einen echten Server.

    python3 apps/vorgaenge/test_startformular.py

Was `webbau` an der Tür /platform/cases/submit tut: die Formulare lesen (nur die
Feldliste, die Einheiten als Auswahl), ein Formular abschicken -> ein Vorgang mit
Prozess, dem Kontext aus dem Formular und dem ersten Schritt nach Einheit aufgelöst.
Dazu die Ablehnungen und die 30 Tage für eine ältere Version.
"""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
DATA = tempfile.mkdtemp(prefix="vorgaenge-startformular-")
os.environ["VORGAENGE_DATA_DIR"] = DATA

import app  # noqa: E402
import einheiten  # noqa: E402
import prozess  # noqa: E402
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
         {"id": urn("m"), "code": "M", "title": "München", "parent": urn("f")}]


class Twin:
    down = False

    def load(self):
        if self.down:
            raise einheiten.Unavailable("Einheiten nicht lesbar (503)")
        return [dict(u) for u in UNITS]


class FakeAuthz:
    url = "http://fake"

    def grants(self, uid):
        return []


TWIN = Twin()
app.STORE = store.Store(os.path.join(DATA, "t.db"))
app.STORE.org = einheiten.Source(load=TWIN.load, create=None)
einheiten.CACHE_SECONDS = 0
app.AUTHZ = FakeAuthz()
S = app.STORE
srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"

SOURCE = {"X-OAAP-Source-Instance": "vuebung-web", "X-OAAP-Source-App": "webbau",
          "X-OAAP-Source-Version": "0.11.0", "X-OAAP-Source-Tenant": "t-vu"}
APPKEY = {**SOURCE, "X-OAAP-User": "instance:vuebung-web"}


def user(uid, roles="user"):
    return {"X-OAAP-User-Id": uid, "X-OAAP-Roles": roles, "X-OAAP-Display-Name": uid}


def call(method, path, headers=None, doc=None):
    h = dict(headers or {})
    data = None
    if doc is not None:
        data = json.dumps(doc).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


PIA = user("u-pia")
MIA = user("u-mia")
for w in (PIA, MIA, user("u-admin", "user,tenant_admin")):
    call("GET", "/", w)
S.add_queue("vertrieb", "Vertrieb")
S.add_queue("vertrieb-hh", "Vertrieb HH")
S.set_member("vertrieb-hh", "u-pia", "handler", "u-admin")
S.add_holder(urn("hh"), "angebotspruefung", "queue", "vertrieb-hh", "u-admin")
S.add_holder(urn("m"), "angebotspruefung", "person", "u-mia", "u-admin")


def model(public=True, writes="kunde email betrag standort eilig", requires="kunde email standort",
          extra_field=""):
    pub = ' oaap:public="true"' if public else ""
    w = f' oaap:writes="{writes}"' if writes else ""
    r = f' oaap:requires="{requires}"' if requires else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:oaap="urn:oaap:bpmn:1"
  id="d" targetNamespace="urn:x">
<bpmn:process id="anfrage_standort" name="Anfrage je Standort">
 <bpmn:extensionElements>
  <oaap:field name="kunde" type="text" label="Ihr Name" description="Vor- und Nachname"/>
  <oaap:field name="email" type="text" label="E-Mail"/>
  <oaap:field name="betrag" type="number" label="Budget"/>
  <oaap:field name="standort" type="unit" label="Standort"/>
  <oaap:field name="eilig" type="yesno" label="Eilig"/>
  <oaap:field name="ok" type="choice" choices="ja nein" label="Geprüft"/>{extra_field}
 </bpmn:extensionElements>
 <bpmn:startEvent id="start" name="Anfrage"{pub}{w}{r}/>
 <bpmn:exclusiveGateway id="gw" name="groß?" oaap:rule="betrag &gt; 5000"/>
 <bpmn:userTask id="pruefen" name="Prüfen" oaap:role="angebotspruefung" oaap:unitField="standort"
   oaap:writes="ok" oaap:requires="ok"/>
 <bpmn:endEvent id="klein" name="klein"/>
 <bpmn:endEvent id="ende" name="fertig"/>
 <bpmn:sequenceFlow id="f1" sourceRef="start" targetRef="gw"/>
 <bpmn:sequenceFlow id="f2" sourceRef="gw" targetRef="pruefen" oaap:option="ja"/>
 <bpmn:sequenceFlow id="f3" sourceRef="gw" targetRef="klein" oaap:option="nein"/>
 <bpmn:sequenceFlow id="f4" sourceRef="pruefen" targetRef="ende"/>
</bpmn:process>
</bpmn:definitions>
""".encode()


# --- 1. Das Modell
m = prozess.parse(model())
sf = prozess.start_form(m)
ok("Modell: der öffentliche Start hat ein Formular mit fünf Feldern, Pflicht markiert",
   [f["name"] for f in sf] == ["kunde", "email", "betrag", "standort", "eilig"]
   and [f["name"] for f in sf if f["required"]] == ["kunde", "email", "standort"]
   and sf[0]["description"] == "Vor- und Nachname", sf)
ok("Modell: ein Start ohne oaap:public hat keins", prozess.start_form(prozess.parse(model(public=False))) is None)
ok("Modell: öffentlich ohne oaap:writes hat keins",
   prozess.start_form(prozess.parse(model(writes="", requires=""))) is None)
for bad, why in ((dict(writes="kunde gibtsnicht", requires=""), "unbekannte Feld 'gibtsnicht'"),
                 (dict(writes="kunde", requires="email"), "requires nennt 'email'")):
    try:
        prozess.parse(model(**bad))
        ok(f"Modell: abgelehnt ({why})", False)
    except prozess.ModelError as e:
        ok(f"Modell: abgelehnt ({why})", any(why in r for r in e.reasons), e.reasons)

S.publish_process("anfrage", model(), "u-admin", "Admin")
S.publish_process("intern", model(public=False).replace(b"anfrage_standort", b"intern"), "u-admin", "Admin")

# --- 2. Die Formulare lesen
st, b = call("GET", "/platform/cases/submit", APPKEY)
forms = json.loads(b).get("forms") if st == 200 else None
ok("Tür: die App liest die Formulare, nur öffentliche",
   st == 200 and [x["key"] for x in forms] == ["anfrage"] and forms[0]["version"] == 1, (st, b))
f0 = {f["name"]: f for f in forms[0]["fields"]} if forms else {}
ok("Tür: der Standort hat die Kürzel als Auswahl", f0.get("standort", {}).get("choices") == ["F", "HH", "M"], f0)
ok("Tür: kein Modell, keine Schritte, keine Rollen in der Antwort",
   "steps" not in text_ if (text_ := b.decode()) else False)
st, _ = call("GET", "/platform/cases/submit", {**SOURCE, **PIA})
ok("Tür: eine Person liest die Formulare nicht (403)", st == 403, st)
TWIN.down = True
st, b = call("GET", "/platform/cases/submit", APPKEY)
fx = {f["name"]: f for f in json.loads(b)["forms"][0]["fields"]}
ok("Tür: Zwilling nicht lesbar -> Standort ohne Auswahl (Text)", "choices" not in fx["standort"], fx)
TWIN.down = False


def submit(fields, version=1, process="anfrage", **extra):
    doc = {"process": process, "version": version, "fields": fields, "queue": "vertrieb",
           "object": {"kind": "webbau.process", "id": "-/abc"}, **extra}
    st, b = call("POST", "/platform/cases/submit", APPKEY, doc)
    return st, json.loads(b or b"{}")


# --- 3. Abschicken: der Leitfall
st, r = submit({"kunde": "Erika Muster", "email": "erika@example.org", "betrag": "8000",
                "standort": "HH", "eilig": "ja"}, title="Anfrage über die Webseite: Erika Muster",
               body="Seite „Angebot“")
ok("Abschicken: 201 mit Nummer und Prozess", st == 201 and r.get("process") == "anfrage", (st, r))
c = S.get(r["number"]) if st == 201 else {}
t = c.get("tech", {})
ok("Vorgang: Kontext aus dem Formular (Ja/Nein als X, Zahl als Text)",
   t.get("context") == {"kunde": "Erika Muster", "email": "erika@example.org", "betrag": "8000",
                        "standort": "HH", "eilig": "X"}, t.get("context"))
ok("Vorgang: Regel betrag > 5000 genommen, wartet bei Prüfen",
   t.get("process", {}).get("at") == "pruefen" and t["process"]["version"] == 1, t.get("process"))
ok("Vorgang: Prüfen nach Einheit aufgelöst (HH: Bereich Vertrieb HH)",
   t.get("process", {}).get("assign", {}).get("via") == "unit"
   and "HH: Bereich Vertrieb HH" in t["process"]["assign"]["path"], t.get("process"))
ok("Vorgang: Titel, Eingang, Herkunft beglaubigt, Objekt der Seite",
   c.get("title") == "Anfrage über die Webseite: Erika Muster" and c.get("queue") == "vertrieb"
   and t.get("attested", {}).get("submitted_by") == "app:vuebung-web"
   and c.get("object_kind") == "webbau.process", c)
hist = c.get("entries", [])
ok("Vorgang: ein Eintrag „Startformular der Webseite“ mit den Feldern",
   any(e["type"] == "context" and e["text"] == "Startformular der Webseite"
       and "kunde" in (e.get("data") or {}).get("changes", {}) for e in hist), hist[:5])
st, b = call("GET", f"/v/{c['number']}", PIA)
ok("Pia (Bereich Vertrieb HH) sieht den Vorgang mit dem Formular von Prüfen",
   st == 200 and "Geprüft" in b.decode() and "Erika Muster" in b.decode(), st)

st, r = submit({"kunde": "Max", "email": "max@example.org", "betrag": "900", "standort": "M"})
c2 = S.get(r["number"]) if st == 201 else {}
ok("kleiner Betrag: Regel nein -> Prozess sofort am Ende, Vorgang geschlossen",
   st == 201 and c2["status"] == "closed" and c2["tech"]["process"].get("done"), (st, r))

# --- 4. Ablehnungen
for fields, why, label in (
        ({"kunde": "A", "email": "a@x.de"}, "Standort: bitte ausfüllen", "Pflichtfeld fehlt"),
        ({"kunde": "A", "email": "a@x.de", "standort": "XX"}, "die Einheit „XX“ gibt es nicht", "unbekannte Einheit"),
        ({"kunde": "A", "email": "a@x.de", "standort": "HH", "betrag": "viel"}, "betrag: eine Zahl", "Zahl"),
        ({"kunde": "A", "email": "a@x.de", "standort": "HH", "ok": "ja"}, "Unbekannte Felder: ok",
         "Feld, das der Start nicht schreibt")):
    st, r = submit(fields)
    ok(f"abgelehnt: {label} (400)", st == 400 and why in r.get("error", ""), (st, r))
st, r = submit({"kunde": "A"}, process="intern")
ok("abgelehnt: Prozess ohne öffentliches Startformular", st == 400 and "kein öffentliches" in r.get("error", ""),
   (st, r))
st, r = submit({"kunde": "A"}, process="gibtsnicht")
ok("abgelehnt: unbekannter Prozess", st == 400 and "Version" in r.get("error", ""), (st, r))
st, r = submit({"kunde": "A"}, version=7)
ok("abgelehnt: unbekannte Version", st == 400 and "Version" in r.get("error", ""), (st, r))
st, _ = call("POST", "/platform/cases/submit", {**SOURCE, **PIA},
             {"process": "anfrage", "version": 1, "fields": {}})
ok("abgelehnt: eine Person an der Tür (403)", st == 403, st)

# --- 5. Versionen (D9): 30 Tage für die ältere
S.publish_process("anfrage", model(extra_field='\n  <oaap:field name="notiz" type="text" label="Notiz"/>'),
                  "u-admin", "Admin")
st, b = call("GET", "/platform/cases/submit", APPKEY)
ok("neue Version: die Tür nennt Version 2", json.loads(b)["forms"][0]["version"] == 2, b)
st, r = submit({"kunde": "Alt", "email": "alt@x.de", "standort": "M"}, version=1)
c3 = S.get(r["number"]) if st == 201 else {}
ok("Version 1 kurz nach Version 2: angenommen, der Vorgang bleibt auf Version 1",
   st == 201 and c3["tech"]["process"]["version"] == 1, (st, r))
with S.lock, S.db:
    S.db.execute("UPDATE processes SET published='2026-01-01T00:00:00Z' WHERE key='anfrage' AND version=2")
st, r = submit({"kunde": "Alt", "email": "alt@x.de", "standort": "M"}, version=1)
ok("Version 1 mehr als 30 Tage nach Version 2: abgelehnt (veraltet)",
   st == 400 and "veraltet" in r.get("error", ""), (st, r))

# --- 6. Die Seite Prozesse sagt es
st, b = call("GET", "/prozess/anfrage", user("u-admin", "user,tenant_admin"))
ok("Seite Prozess: „Startformular für Webseiten: ja“ mit den Feldern",
   st == 200 and "Startformular für Webseiten: <b>ja</b>" in b.decode() and "Standort *" in b.decode(), st)

srv.shutdown()
print("")
print("ALLE PASS" if not fails else f"{fails} FAIL")
sys.exit(1 if fails else 0)
