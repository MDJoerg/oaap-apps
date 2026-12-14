"""Das Prozessformular (webbau 0.11.0, RFC-0152 Stufe 3). Aufruf: py -3 test_prozessformular.py

Die Tür /platform/cases/submit ist eine Attrappe, die antwortet wie vorgaenge 0.29.0:
GET mit den öffentlichen Startformularen, POST mit `process` startet den Prozess oder
lehnt ab (dann geht der Rückfall ohne Prozess hin). Geprüft: Modell, Editor, Einfrieren
beim Veröffentlichen, das Formular ohne Skript, Annahme, Ablehnungen, Ausgang.
"""
import http.client
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="webbau-prozess-")
os.environ["WEBBAU_DATA_DIR"] = TMP
os.environ["WEBBAU_SITE_URL"] = "https://firma.example"

from webbau import forms, model, render  # noqa: E402
import app  # noqa: E402

FAILS = []
COUNT = [0]


def check(name, cond, detail=""):
    COUNT[0] += 1
    print("PASS" if cond else "FAIL", name, "" if cond else str(detail)[:500])
    if not cond:
        FAILS.append(name)


FIELDS = [{"name": "kunde", "type": "text", "label": "Ihr Name", "description": "Vor- und Nachname",
           "required": True, "max": 120},
          {"name": "betrag", "type": "number", "label": "Budget", "description": "", "required": False},
          {"name": "standort", "type": "unit", "label": "Standort", "description": "", "required": True,
           "max": 200, "choices": ["HH", "M"]},
          {"name": "eilig", "type": "yesno", "label": "Eilig", "description": "", "required": False},
          {"name": "wunsch", "type": "text", "label": "Ihr Anliegen", "description": "", "required": False,
           "max": 2000}]
FAKE = {"version": 1, "cases": [], "down": False, "refuse": False, "forms": True}


class FakeCases(BaseHTTPRequestHandler):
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
        if FAKE["down"]:
            return self.reply(502, {})
        forms_ = [{"key": "anfrage", "version": FAKE["version"], "name": "Anfrage je Standort",
                   "fields": FIELDS}] if FAKE["forms"] else []
        self.reply(200, {"default": "eingang", "queues": [{"id": "eingang", "title": "Eingang"},
                                                          {"id": "vertrieb", "title": "Vertrieb"}],
                         "forms": forms_})

    def do_POST(self):
        if FAKE["down"]:
            return self.reply(502, {})
        doc = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if doc.get("process") and FAKE["refuse"]:
            return self.reply(400, {"error": "Diese Version des Formulars ist veraltet."})
        FAKE["cases"].append(doc)
        self.reply(201, {"ok": True, "number": len(FAKE["cases"]), "id": "x"})


fsrv = ThreadingHTTPServer(("127.0.0.1", 0), FakeCases)
threading.Thread(target=fsrv.serve_forever, daemon=True).start()
app.CASES = forms.Cases(f"http://127.0.0.1:{fsrv.server_address[1]}/platform/cases/submit", "k-test",
                        os.path.join(TMP, "outbox"))
srv = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
ADMIN = {"X-OAAP-User": "anna", "X-OAAP-Roles": "admin"}
W = dict(ADMIN, **{"X-Webbau": "1"})
FORM_CT = {"Content-Type": "application/x-www-form-urlencoded"}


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
    return r.status, dict(r.getheaders()), r.read()


def op(o):
    st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
    o = dict(o, rev=json.loads(b)["site"]["rev"])
    st, _, b = req("POST", "/edit/api/op", o, W)
    return st, json.loads(b)


# --- Modell
nb = model.new_block("process")
check("Modell: Baustein mit Prozess und Eingang, sofort brauchbar",
      nb["process"] == "" and nb["queue"] == "" and nb["title"] == "Ihre Anfrage" and nb["button_text"] == "Absenden")
try:
    model.clean_process("Anfrage!")
    check("Modell: Prozesskennung geprüft", False)
except model.OpError:
    check("Modell: Prozesskennung geprüft", model.clean_process("anfrage") == "anfrage")

# --- Editor
st, r = op({"op": "add_block", "page": "", "type": "process"})
pid = r.get("new_block")
check("Editor: Baustein eingefügt", st == 200 and pid, r)
ck = r["checks"][""]
check("Ampel: ohne Prozess rot", any(l == "err" and "ohne Prozess" in t for l, t in ck), ck)
st, _, b = req("GET", "/edit/preview/", headers=ADMIN)
check("Editor: Auswahl der Prozesse aus den Vorgängen",
      b'data-wb-select="process"' in b and "Anfrage je Standort (V1)".encode() in b
      and "Noch kein Prozess gewählt".encode() in b, b[-2000:])
st, r = op({"op": "set_field", "page": "", "block": pid, "path": "process", "value": "anfrage"})
st2, _, b = req("GET", "/edit/preview/", headers=ADMIN)
check("Editor: gewählt, die Felder erscheinen als Vorschau",
      st == 200 and '<option value="anfrage" selected>'.encode() in b and "Ihr Name".encode() in b
      and "Budget (freiwillig)".encode() in b, b[-2000:])
check("Ampel: grün mit Prozess", any(l == "ok" and "Anfrage je Standort" in t for l, t in r["checks"][""]), r["checks"][""])
req("POST", "/edit/api/op", {"op": "set_field", "page": "", "block": pid, "path": "queue", "value": "vertrieb"}, W)

# --- Veröffentlichen friert ein
req("POST", "/edit/api/publish", {}, W)
pubjson = app.load_published()
blk = next(b for b in pubjson["pages"][0]["blocks"] if b["id"] == pid)
check("Veröffentlichen: Feldliste eingefroren (Version 1)",
      blk.get("form", {}).get("version") == 1 and [f["name"] for f in blk["form"]["fields"]]
      == ["kunde", "betrag", "standort", "eilig", "wunsch"], blk.get("form"))
st, _, b = req("GET", "/")
h = b.decode()
check("Seite: echtes Formular ohne Skript an /_form/prozess",
      'action="/_form/prozess"' in h and 'name="website"' in h and "<script src" not in h
      and f'id="formular-{pid}"' in h, h[-1500:])
check("Seite: Felder nach Typ (Pflicht, Zahl, Auswahl, Ja/Nein, mehrzeilig, Hilfetext)",
      '<input name="f_kunde" maxlength="120" required>' in h
      and '<input type="number" step="any" name="f_betrag">' in h
      and '<option value="HH">HH</option>' in h and '<option value="nein">Nein</option>' in h
      and '<textarea name="f_wunsch" rows="5" maxlength="2000">' in h
      and '<small class="wb-help">Vor- und Nachname</small>' in h and "Budget (freiwillig)" in h, h[-2500:])

GOOD = {"p": "", "b": pid, "website": "", "f_kunde": "Erika  Muster", "f_betrag": "8000,50",
        "f_standort": "HH", "f_eilig": "ja", "f_wunsch": "Bitte\nrückrufen", "consent": "1"}


def send(fields, headers=None):
    return req("POST", "/_form/prozess", urlencode(fields).encode(), dict(FORM_CT, **(headers or {})))


st, hd, _ = send(GOOD)
c = FAKE["cases"][-1] if FAKE["cases"] else {}
check("Abschicken: 303 Danke, Prozess mit Version und Feldern",
      st == 303 and hd.get("Location") == f"/_form/danke?k=p&p=&b={pid}"
      and c.get("process") == "anfrage" and c.get("version") == 1 and c.get("queue") == "vertrieb"
      and c.get("fields") == {"kunde": "Erika  Muster", "betrag": "8000.50", "standort": "HH", "eilig": "ja",
                              "wunsch": "Bitte\nrückrufen"}
      and c.get("object") == {"kind": "webbau.process", "id": f"-/{pid}"}
      and c.get("title") == "Anfrage je Standort über die Webseite: Erika  Muster", (st, hd, c))
st, _, b = req("GET", hd.get("Location", "/"))
check("Danke-Seite mit dem Text des Bausteins", st == 200 and "Ihre Anfrage ist angekommen".encode() in b)
n = len(FAKE["cases"])
for fields, why, label in ((dict(GOOD, f_kunde=""), "„Ihr Name“", "Pflichtfeld"),
                           (dict(GOOD, f_betrag="viel"), "bitte eine Zahl", "Zahl"),
                           (dict(GOOD, f_standort="XX"), "angebotenen Werte", "Auswahl"),
                           (dict(GOOD, f_eilig="vielleicht"), "Ja oder Nein", "Ja/Nein"),
                           (dict(GOOD, consent=""), "stimmen Sie zu", "Einwilligung")):
    st, _, b = send(fields)
    check(f"abgelehnt: {label}", st == 400 and why in b.decode(), (st, b.decode()[-400:]))
st, _, _ = send(dict(GOOD, website="http://spam"))
check("Köder: still verworfen", st == 303 and len(FAKE["cases"]) == n)

# --- Die Vorgänge lehnen ab (z. B. veraltete Version): Rückfall ohne Prozess
FAKE["refuse"] = True
st, _, _ = send(dict(GOOD, f_kunde="Max"), {"X-Forwarded-For": "10.0.0.3"})
c = FAKE["cases"][-1]
check("Rückfall: ein Vorgang ohne Prozess mit allen Angaben",
      st == 303 and "process" not in c and c["kind"] == "question" and "Ihr Name: Max" in c["body"]
      and "nicht angenommen" in c["body"] and c["queue"] == "vertrieb", c)
FAKE["refuse"] = False

# --- Vorgänge weg: wartet im Ausgang, der Rückfall reist mit
FAKE["down"] = True
st, _, _ = send(dict(GOOD, f_kunde="Lena"), {"X-Forwarded-For": "10.0.0.4"})
check("Ausgang: wartet", st == 303 and app.CASES.waiting() == 1)
FAKE["down"] = False
FAKE["refuse"] = True
check("Ausgang: nachgereicht über den Rückfall", app.CASES.flush() == 1 and app.CASES.waiting() == 0
      and "process" not in FAKE["cases"][-1] and "Lena" in FAKE["cases"][-1]["body"]
      and "_fallback" not in FAKE["cases"][-1], FAKE["cases"][-1])
FAKE["refuse"] = False
FAKE["down"] = True
send(dict(GOOD, f_kunde="Jo"), {"X-Forwarded-For": "10.0.0.5"})
FAKE["down"] = False
check("Ausgang: nachgereicht mit Prozess, ohne den Rückfall im Inhalt",
      app.CASES.flush() == 1 and FAKE["cases"][-1].get("process") == "anfrage"
      and "_fallback" not in FAKE["cases"][-1], FAKE["cases"][-1])

# --- Neue Version beim Prozess: Ampel gelb bis neu veröffentlicht
FAKE["version"] = 2
app.CASES._info["at"] = 0
st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
ck = json.loads(b)["checks"][""]
check("Ampel: neue Version → neu veröffentlichen", any(l == "warn" and "neue Version 2" in t for l, t in ck), ck)
req("POST", "/edit/api/publish", {}, W)
blk = next(b for b in app.load_published()["pages"][0]["blocks"] if b["id"] == pid)
check("neu veröffentlicht: Version 2 eingefroren", blk["form"]["version"] == 2)

# --- Vorgänge beim Veröffentlichen nicht erreichbar: die bisherige Feldliste bleibt
FAKE["down"] = True
req("POST", "/edit/api/publish", {}, W)
blk = next(b for b in app.load_published()["pages"][0]["blocks"] if b["id"] == pid)
check("Vorgänge weg beim Veröffentlichen: Feldliste bleibt", (blk.get("form") or {}).get("version") == 2)
FAKE["down"] = False

# --- Prozess nicht mehr öffentlich: Formular verschwindet beim Veröffentlichen
FAKE["forms"] = False
app.CASES._info["at"] = 0
st, _, b = req("GET", "/edit/api/site", headers=ADMIN)
check("Ampel: kein öffentliches Startformular mehr → rot",
      any(l == "err" and "kein öffentliches Startformular" in t for l, t in json.loads(b)["checks"][""]))
req("POST", "/edit/api/publish", {}, W)
st, _, b = req("GET", "/")
check("ohne Startformular erscheint der Baustein nicht", b'action="/_form/prozess"' not in b)
st, _, b = send(GOOD)
check("Abschicken an einen Baustein ohne Feldliste: abgelehnt", st == 400 and "nicht verfügbar" in b.decode())

srv.shutdown()
fsrv.shutdown()
print("")
print(f"{COUNT[0] - len(FAILS)}/{COUNT[0]} PASS" if not FAILS else f"{len(FAILS)} FAIL: {FAILS}")
sys.exit(1 if FAILS else 0)
