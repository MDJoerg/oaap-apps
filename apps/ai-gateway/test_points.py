#!/usr/bin/env python3
"""KI-Punkte (RFC-0155 Stufe 1, Spec 0.11 §5.2) — von innen und von außen.

Gespielt wird wie in test_gateway.py gegen eine Papier-Bezugsquelle. Geprüft
werden die Köder aus RFC-0155 §12, soweit sie Stufe 1 betreffen:

- ein geänderter Satz lässt vergangene Zeilen, wie sie sind (Schnappschuss);
- Ausweichen auf ein schwereres Ziel bucht die schwereren Punkte, und der
  Modellname zeigt das schwerere als Höchstes;
- ein Aufrufer, der `usage.oaap_points` oder `X-OAAP-Points` schickt, ändert
  nichts — und auch eine Quelle nicht, die selbst so ein Feld schreibt;
- ohne Token-Zahlen „ohne Punkte“, nie geschätzt;
- Ampel und Obergrenze sind vorher und nachher dieselben.

Run: python3 apps/ai-gateway/test_points.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

ok = fail = 0


def check(label, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  PASS  {label}")
    else:
        fail += 1
        print(f"  FAIL  {label} {detail}")


import points  # noqa: E402

print("-- points.py für sich")
check("leer heißt kein Satz", points.parse_rate("") is None and points.parse_rate(None) is None)
check("Komma und Punkt", points.parse_rate("1,5") == 1.5 and points.parse_rate("2.25") == 2.25)
check("0 ist ein Satz", points.parse_rate("0") == 0.0)
for bad in ("-1", "abc", "1e3", "1,23456", "99999999"):
    try:
        points.parse_rate(bad)
        check(f"„{bad}“ abgelehnt", False)
    except ValueError:
        check(f"„{bad}“ abgelehnt", True)
try:
    points.parse_rate(True)
    check("true ist keine Zahl", False)
except ValueError:
    check("true ist keine Zahl", True)
check("Rechnung: 11 ein, 5 aus bei 100/400", points.compute(11, 5, (100, 400)) == 3.1)
check("ohne Satz keine Punkte", points.compute(11, 5, None) is None)
check("ohne Token-Zahlen keine Punkte", points.compute(None, None, (1, 1)) is None)
check("nur Eingabe (Embedding): Ausgabe zählt 0", points.compute(2000, None, (1, 9)) == 2.0)
check("Faktor wirkt", points.compute(1000, 1000, (1, 1), 0.5) == 1.0)
check("typische Antwort = 500/500", points.typical((2, 6)) == 4.0)
check("halber Satz ist keiner", points.rate_of({"points_in": 1, "points_out": None}) is None)
check("Kopfzeile kurz", points.rate_header((1.5, 6.0), 1.0) == "in=1.5, out=6, factor=1")
check("annotate ersetzt fremde Punkte",
      points.annotate({"usage": {"prompt_tokens": 1, "oaap_points": 999}}, 2.5)["usage"]["oaap_points"] == 2.5)
check("annotate ohne Punkte entfernt fremde",
      "oaap_points" not in points.annotate({"usage": {"oaap_points": 9}}, None)["usage"])
check("annotate ohne usage: nichts", points.annotate({"choices": []}, 1) is None)
check("Rumpf ohne JSON bleibt Byte für Byte", points.annotate_body(b"kein json", 1) == b"kein json")


# --------------------------------------------------------- Papier-Bezugsquelle

class Fake:
    fail_times = 0
    support_usage = True
    claim = False          # die Quelle schreibt selbst usage.oaap_points (Köder)
    no_counts = False      # die Quelle nennt keine Token-Zahlen


class FakeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        payload = json.dumps({"object": "list", "data": [{"id": "klein"}, {"id": "gross"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if Fake.fail_times > 0:
            Fake.fail_times -= 1
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        usage = {"prompt_tokens": 11, "completion_tokens": 5}
        if Fake.claim:
            usage["oaap_points"] = 777
        if body.get("stream_options") and not Fake.support_usage:
            payload = b'{"error":{"message":"stream_options unbekannt"}}'
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            lines = [b'data: {"choices":[{"delta":{"content":"Hal"}}]}\n\n']
            if Fake.support_usage and body.get("stream_options"):
                lines.append(b"data: " + json.dumps({"choices": [], "usage": usage}).encode() + b"\n\n")
            lines.append(b"data: [DONE]\n\n")
            for line in lines:
                self.wfile.write(b"%x\r\n" % len(line) + line + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
            return
        doc = {"id": "x", "choices": [{"message": {"role": "assistant", "content": "Hallo"}}]}
        if not Fake.no_counts:
            doc["usage"] = usage
        payload = json.dumps(doc).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def start(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


fake = start(FakeHandler)
FAKE_URL = f"http://127.0.0.1:{fake.server_address[1]}/v1"

TMP = tempfile.mkdtemp(prefix="aigw-points-")
os.environ["AIGW_DATA_DIR"] = TMP
os.environ["AIGW_SUPPLIERS"] = (f"lokal={FAKE_URL} light=green\n"
                                f"fern={FAKE_URL} light=red\n"
                                f"ohne={FAKE_URL} light=green")
os.environ["AIGW_SUPPLIER_KEYS"] = ""
os.environ["AIGW_ALIASES"] = ("mix = lokal:klein, fern:gross\n"
                              "leicht = lokal:klein\n"
                              "halb = lokal:klein, ohne:klein")
os.environ["AIGW_TIMEOUT_SECONDS"] = "20"
os.environ["AIGW_MASTER_KEY"] = "test-hauptschluessel-0123456789abcdef"

import app  # noqa: E402
import setupdoor  # noqa: E402
import store  # noqa: E402

gw = start(app.Handler)
BASE = f"http://127.0.0.1:{gw.server_address[1]}"


def call(path, method="GET", key=None, body=None, admin=False, form=None, extra=None):
    data, headers = None, dict(extra or {})
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if form is not None:
        data = urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if key:
        headers["Authorization"] = "Bearer " + key
    if admin:
        headers["X-OAAP-User"] = "joerg"
        headers["X-OAAP-Roles"] = "admin,user"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def last():
    return store.recent(app.DB, None, 1)[0]


def models(key, extra=None):
    status, body, _ = call("/v1/models", key=key, extra=extra)
    return {m["id"]: m for m in json.loads(body)["data"]}


def chat(key, model, stream=False, extra=None, body_extra=None):
    body = {"model": model, "messages": [{"role": "user", "content": "Hallo"}]}
    if stream:
        body["stream"] = True
    body.update(body_extra or {})
    return call("/v1/chat/completions", "POST", key=key, body=body, extra=extra)


KEY, _ = store.issue(app.DB, "laptop", "test", ceiling="red")
GREEN, _ = store.issue(app.DB, "nur-gruen", "test", ceiling="green")

print("\n-- vor dem ersten Satz: keine Punkte, Ampel wie bisher")
before = models(KEY)
before_green = models(GREEN)
check("kein oaap_points ohne Satz", not any(k.startswith("oaap_points") for m in before.values() for k in m))
status, body, headers = chat(KEY, "leicht")
check("Aufruf ohne Satz beantwortet", status == 200)
check("keine Punkte-Kopfzeilen", "X-OAAP-Points" not in headers and "X-OAAP-Points-Rate" not in headers)
check("usage ohne oaap_points", "oaap_points" not in json.loads(body)["usage"])
row = last()
check("Zeile ohne Punkte und ohne Satz", row["points"] is None and row["points_in"] is None)

print("\n-- Satz setzen über die Seite (Betreiber)")
status, body, _ = call("/supplier-points", "POST", admin=True,
                       form={"name": "lokal", "points_in": "100", "points_out": "400"})
check("gesetzt", status == 200 and "KI-Punkte von „lokal“ gesetzt" in body.decode(), body[:300])
status, body, _ = call("/supplier-points", "POST", admin=True,
                       form={"name": "fern", "points_in": "1000", "points_out": "3000"})
check("zweite Quelle gesetzt", "gesetzt" in body.decode())
status, body, _ = call("/supplier-points", "POST", admin=True,
                       form={"name": "ohne", "points_in": "5", "points_out": ""})
check("halber Satz abgelehnt", "beide Zahlen" in body.decode())
status, body, _ = call("/supplier-points", "POST", admin=True,
                       form={"name": "ohne", "points_in": "-2", "points_out": "1"})
check("negativer Satz abgelehnt", "keine Zahl ab 0" in body.decode())
check("ohne bleibt ohne Satz", points.rate_of(app.SUPPLIERS["ohne"]) is None)
check("Prüfspur: alt → neu",
      any(r["action"] == "supplier.points" and r["subject"] == "lokal"
          and "kein Satz → ein=100 aus=400" in r["detail"] for r in store.audit(app.DB)))
status, body, _ = call("/quellen?name=lokal", admin=True)
text = body.decode()
check("Seite der Quelle: Formular und typische Antwort",
      'action="supplier-points"' in text and "typische Antwort ≈ 250" in text, text[-800:])
status, body, _ = call("/quellen", admin=True)
check("Liste der Quellen: Spalte KI-Punkte", "KI-Punkte ein/aus" in body.decode()
      and "kein Satz" in body.decode())
status, body, _ = call("/supplier-points", "POST", form={"name": "lokal", "points_in": "1",
                                                          "points_out": "1"})
check("ohne admin kein Setzen", status == 403 and points.rate_of(app.SUPPLIERS["lokal"]) == (100, 400))

print("\n-- /v1/models: Spanne je Modellname, Ampel unverändert")
after = models(KEY)
check("Ampel gleich wie vorher", {k: v["oaap_light"] for k, v in after.items()}
      == {k: v["oaap_light"] for k, v in before.items()})
check("mix: Höchstes = fern, Niedrigstes = lokal",
      (after["mix"]["oaap_points_in"], after["mix"]["oaap_points_out"],
       after["mix"]["oaap_points_in_min"], after["mix"]["oaap_points_out_min"]) == (1000, 3000, 100, 400),
      after["mix"])
check("leicht: ein Ziel, Spanne ohne Breite",
      after["leicht"]["oaap_points_in"] == after["leicht"]["oaap_points_in_min"] == 100)
check("halb: ein Ziel ohne Satz → keine Spanne", "oaap_points_in" not in after["halb"], after["halb"])
green = models(GREEN)
check("nur-grün sieht mix nur über lokal", green["mix"]["oaap_points_in"] == 100
      and green["mix"]["oaap_light"] == before_green["mix"]["oaap_light"], green["mix"])
red_asked = models(KEY, {"X-OAAP-Light": "green"})
check("X-OAAP-Light green: Spanne nur über grüne Ziele", red_asked["mix"]["oaap_points_in"] == 100)

print("\n-- ein Aufruf trägt seine Punkte")
status, body, headers = chat(KEY, "leicht")
doc = json.loads(body)
check("usage.oaap_points = 3.1", doc["usage"].get("oaap_points") == 3.1, doc["usage"])
check("Token-Zahlen der Quelle bleiben", doc["usage"]["prompt_tokens"] == 11)
check("X-OAAP-Points-Rate", headers.get("X-OAAP-Points-Rate") == "in=100, out=400, factor=1", headers)
check("X-OAAP-Points", headers.get("X-OAAP-Points") == "3.1")
row = last()
check("Zeile: Punkte, Satz und Faktor", (row["points"], row["points_in"], row["points_out"],
                                         row["points_factor"]) == (3.1, 100, 400, 1.0), dict(row))
check("bytes_down = was der Verbraucher bekam", row["bytes_down"] == len(body))

print("\n-- Köder: Aufrufer und Quelle setzen keine Punkte")
Fake.claim = True
status, body, headers = chat(KEY, "leicht", extra={"X-OAAP-Points": "0", "X-OAAP-Points-Rate": "in=0, out=0, factor=0"},
                             body_extra={"usage": {"oaap_points": 0}})
Fake.claim = False
check("eigene Zahl statt 777 oder 0", json.loads(body)["usage"]["oaap_points"] == 3.1, body)
check("Zeile ebenso", last()["points"] == 3.1)

print("\n-- Strom: Punkte im letzten usage-Stück")
status, body, headers = chat(KEY, "leicht", stream=True)
text = body.decode()
check("Satz-Kopfzeile auch im Strom", headers.get("X-OAAP-Points-Rate") == "in=100, out=400, factor=1")
check("kein X-OAAP-Points im Strom (am Anfang unbekannt)", "X-OAAP-Points" not in headers)
usage_lines = [json.loads(line[5:]) for line in text.splitlines()
               if line.startswith("data:") and '"usage"' in line]
check("usage-Stück mit oaap_points", usage_lines and usage_lines[-1]["usage"]["oaap_points"] == 3.1, text)
check("Inhalt geht durch", '"Hal"' in text and "[DONE]" in text)
check("Zeile mit Punkten", last()["points"] == 3.1 and last()["outcome"] == "ok")
check("bytes_down = Nutzinhalt mit Punkten", last()["bytes_down"] == len(body))
Fake.support_usage = False
status, body, headers = chat(KEY, "leicht", stream=True)
Fake.support_usage = True
row = last()
check("Quelle ohne Zahlen im Strom: ohne Punkte, Satz trotzdem gemerkt",
      row["points"] is None and row["points_in"] == 100 and row["outcome"] == "ok_no_usage_support",
      dict(row))
Fake.no_counts = True
status, body, headers = chat(KEY, "leicht")
Fake.no_counts = False
check("ohne Token-Zahlen: keine Punkte, keine Kopfzeile, nie geschätzt",
      last()["points"] is None and "X-OAAP-Points" not in headers
      and headers.get("X-OAAP-Points-Rate"), headers)

print("\n-- Ausweichen auf das schwerere Ziel")
Fake.fail_times = 1
status, body, headers = chat(KEY, "mix")
row = last()
check("geantwortet hat fern", status == 200 and row["supplier"] == "fern", dict(row))
check("gebucht die Punkte von fern", row["points"] == 26.0 and json.loads(body)["usage"]["oaap_points"] == 26,
      dict(row))
check("Kopfzeile nennt den Satz von fern", headers.get("X-OAAP-Points-Rate") == "in=1000, out=3000, factor=1")

print("\n-- Schnappschuss: ein neuer Satz schreibt nichts um")
ids_before = {r["id"]: r["points"] for r in store.recent(app.DB, None, 50)}
call("/supplier-points", "POST", admin=True, form={"name": "lokal", "points_in": "1", "points_out": "1"})
ids_after = {r["id"]: r["points"] for r in store.recent(app.DB, None, 50)}
check("alte Zeilen unverändert", ids_before == ids_after)
chat(KEY, "leicht")
check("neuer Aufruf mit neuem Satz", last()["points"] == 0.02, last()["points"])
call("/supplier-points", "POST", admin=True, form={"name": "lokal", "points_in": "", "points_out": ""})
check("beide leer = Satz entfernt", points.rate_of(app.SUPPLIERS["lokal"]) is None)
call("/supplier-points", "POST", admin=True, form={"name": "lokal", "points_in": "100", "points_out": "400"})

print("\n-- /v1/usage und /report/v1/usage")
status, body, _ = call("/v1/usage", key=KEY)
doc = json.loads(body)
rows = list(app.DB.execute("SELECT points FROM usage WHERE key_id=(SELECT id FROM keys WHERE label='laptop')"))
expected = round(sum(r["points"] or 0 for r in rows), 2)
check("points = Summe der Zeilen", doc["points"] == expected, (doc["points"], expected))
check("points_this_month (alles heute)", doc["points_this_month"] == expected)
check("calls_without_points", doc["calls_without_points"] == sum(1 for r in rows if r["points"] is None))
check("recent mit points", "points" in doc["recent"][0])
status, body, _ = call("/report/v1/usage?from=2020-01&to=2100-01&group_by=supplier", admin=True)
rep = json.loads(body)
check("Bericht: Kennzahl points", status == 200 and rep["totals"]["points"] == expected, rep["totals"])
check("Bericht: calls_without_points", rep["totals"]["calls_without_points"] >= 3)
by = {g["supplier"]: g for g in rep["groups"]}
check("Bericht: fern mit 26 Punkten", by["fern"]["points"] == 26.0, by.get("fern"))
status, body, _ = call("/report/v1/usage?from=2020-01&to=2100-01&format=csv", admin=True)
check("CSV mit points", "points" in body.decode().splitlines()[0])
status, body, _ = call("/auswertung?mass=points", admin=True)
check("Auswertung: Maß KI-Punkte", status == 200 and "KI-Punkte" in body.decode())
status, body, _ = call("/anfragen", admin=True)
check("Letzte Anfragen: Spalte KI-Punkte", "KI-Punkte" in body.decode() and "3,1" in body.decode())
status, body, _ = call("/schluessel?etikett=laptop", admin=True)
check("Schlüsselseite: KI-Punkte", "KI-Punkte" in body.decode())

print("\n-- Einrichtungstür: Satz mitgeben, nie überschreiben")
door = setupdoor.Door(app.DB, lambda: app.MODE, lambda: app.MASTER, app.reload_supply,
                      lambda n: {"status": 200, "ms": 1}, lambda: (app.SUPPLIERS, app.ALIASES))
res = door.apply([{"kind": "supplier", "id": "neu", "url": FAKE_URL, "light": "green",
                   "points_in": 2, "points_out": 8}], False, "rezept")[0]
check("angelegt mit Satz", res["result"] == "made" and points.rate_of(app.SUPPLIERS["neu"]) == (2, 8), res)
res = door.apply([{"kind": "supplier", "id": "neu", "url": FAKE_URL, "light": "green",
                   "points_in": 2, "points_out": 8}], False, "rezept")[0]
check("gleich: present", res["result"] == "present", res)
res = door.apply([{"kind": "supplier", "id": "lokal", "url": FAKE_URL, "light": "green",
                   "points_in": 9, "points_out": 9}], False, "rezept")[0]
check("anderer Satz eines Menschen: conflict, bleibt", res["result"] == "conflict"
      and "KI-Punkte" in res["note"] and points.rate_of(app.SUPPLIERS["lokal"]) == (100, 400), res)
res = door.apply([{"kind": "supplier", "id": "ohne", "url": FAKE_URL, "light": "green",
                   "points_in": 3, "points_out": 3}], False, "rezept")[0]
check("fehlender Satz wird gesetzt", res["result"] == "present"
      and points.rate_of(app.SUPPLIERS["ohne"]) == (3, 3), res)
res = door.apply([{"kind": "supplier", "id": "x2", "url": FAKE_URL, "light": "green",
                   "points_in": 3}], False, "rezept")[0]
check("halber Satz: refused", res["result"] == "refused", res)
res = door.apply([{"kind": "supplier", "id": "x3", "url": FAKE_URL, "light": "green",
                   "points_in": "3", "points_out": "3"}], False, "rezept")[0]
check("Text statt Zahl: refused", res["result"] == "refused", res)

print("\n-- keine Person, kein Inhalt")
cols = {r["name"] for r in app.DB.execute("PRAGMA table_info(usage)")}
check("keine Personen-Spalte in usage", not any(c in cols for c in ("user", "person", "user_id")), cols)

gw.shutdown()
fake.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
