"""Tests der KI-Punkte im Chat (RFC-0155 Stufe 2): kipunkte.py allein und die App gegen ein
nachgebautes KI-Gateway (Destination ki), ohne MCP-Gateway.

Aufruf: py -3 test_kipunkte.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
RESULTS = []


def check(name, ok, info=None):
    RESULTS.append(bool(ok))
    print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok or info is None else f"  {info!r}"[:600]))


import kipunkte as kp  # noqa: E402

# ------------------------------------------------------------------ Satz und Antwort
check("Satz aus dem Kopf: in, out, factor", kp.parse_rate("in=1.5, out=6, factor=1") == {"in": 1.5, "out": 6, "factor": 1})
check("Satz: fehlt ein Teil oder ist er keine Zahl -> None",
      kp.parse_rate("in=1, out=2") is None and kp.parse_rate("in=1, out=x, factor=1") is None
      and kp.parse_rate("") is None and kp.parse_rate(None) is None and kp.parse_rate("in=-1, out=2, factor=1") is None)
u = kp.usage_of({"usage": {"prompt_tokens": 1000, "completion_tokens": 500, "oaap_points": 6.0}}, "in=2, out=8, factor=1")
check("Antwort: Token, Punkte, Faktor", u == {"in": 1000, "out": 500, "points": 6, "factor": 1}, u)
check("Antwort ohne usage -> None (das Gateway nannte nichts)", kp.usage_of({"choices": []}) is None)
u = kp.usage_of({"usage": {"prompt_tokens": 10, "completion_tokens": 5}})
check("Antwort ohne oaap_points -> ohne Punkte, nie geschätzt", u == {"in": 10, "out": 5, "points": None, "factor": None}, u)
bad = [kp.usage_of({"usage": {"oaap_points": v}})["points"] for v in (-5, True, float("nan"), float("inf"), 1e12, "6")]
check("Köder: negativ, bool, NaN, unendlich, riesig, Text -> ohne Punkte", bad == [None] * 6, bad)
check("Köder: Tokenzahlen als bool oder negativ zählen nicht",
      kp.usage_of({"usage": {"prompt_tokens": True, "completion_tokens": -1}})["in"] is None)

# ------------------------------------------------------------------ Summen
s = kp.sum_usage([{"in": 10, "out": 5, "points": 1.25, "factor": 1}, {"in": 20, "out": 5, "points": None},
                  {"in": 1, "out": 1, "points": 2, "factor": 1.5}])
check("Summe: Punkte der Züge mit Punkten, Züge ohne gezählt, letzter Faktor",
      s == {"points": 3.25, "in": 31, "out": 11, "steps": 3, "without": 1, "factor": 1.5}, s)
check("Summe: nur Züge ohne Punkte -> points None", kp.sum_usage([{"points": None}])["points"] is None)
check("Summe: nichts -> None", kp.sum_usage([]) is None)
msgs = [{"role": "user", "content": "a"},
        {"role": "assistant", "content": "", "tool_calls": [{}], "usage": {"in": 1, "out": 1, "points": 2}},
        {"role": "tool", "content": "r"},
        {"role": "assistant", "content": "Fertig", "usage": {"in": 1, "out": 1, "points": 3}},
        {"role": "assistant", "by": "chat", "content": "Pause", "usage": {"points": 99}},
        {"role": "user", "content": "b"},
        {"role": "assistant", "content": "Ohne", "usage": {"in": 2, "out": 2, "points": None}},
        {"role": "user", "content": "c"},
        {"role": "assistant", "content": "Alt ohne usage"}]
pa = kp.per_answer(msgs)
check("Je Antwort: Werkzeugschritte zählen zur Antwort; Sätze des Chats zählen nicht; ohne usage keine Zeile",
      sorted(pa) == [3, 6] and pa[3]["points"] == 5 and pa[3]["steps"] == 2 and pa[6]["points"] is None, pa)
check("Je Gespräch: alle Modellzüge", kp.of_conversation(msgs)["points"] == 5 and kp.of_conversation(msgs)["steps"] == 3)

# ------------------------------------------------------------------ Modelle
e = kp.model_entry({"id": "x", "oaap_points_in": 2, "oaap_points_out": 8, "oaap_points_in_min": 1,
                    "oaap_points_out_min": 2, "oaap_tools": True, "oaap_context": 32000})
check("Modell: Spanne und typische Antwort (500/500)",
      e["typical"] == 5 and e["typical_min"] == 1.5 and e["tools"] is True and e["context"] == 32000, e)
e = kp.model_entry({"oaap_points_in": 2, "oaap_points_out": 8})
check("Modell: ohne _min gilt das Höchste auch als Leichtestes", e["typical_min"] == 5, e)
e = kp.model_entry({"oaap_points_in": 2, "oaap_tools": "ja", "oaap_context": True})
check("Modell: halber Satz -> ohne Punkte; Eigenschaften nur in ihrer Form",
      e["typical"] is None and e["points_in"] is None and e["tools"] is None and e["context"] is None, e)


def M(i, light, pin, pout, tools=None, ctx=None):
    return dict({"id": i, "light": light}, **kp.model_entry(
        {"oaap_points_in": pin, "oaap_points_out": pout, "oaap_tools": tools, "oaap_context": ctx}))


models = [M("gross", "yellow", 2, 8, True, 8000), M("klein", "green", 0.5, 1.5, True, 32000),
          M("mittel", "yellow", 1, 4, True, 8000), M("rotbillig", "red", 0.1, 0.1, True, 99999),
          M("ohnewerkzeug", "green", 0.1, 0.1, False, 99999), M("kurz", "green", 0.1, 0.1, True, 4000),
          M("knapp", "green", 1.1, 4, True, 8000), {"id": "ohne", "light": "green", "typical": None}]
h = kp.saving_hint(models, "gross", True, "yellow")
check("Spar-Hinweis: das günstigste Modell, das nichts aufgibt",
      h == {"model": "klein", "typical": 1, "from": "gross", "from_typical": 5, "light": "green"}, h)
check("... nie eine laxere Ampel (rot statt gelb), nie ohne Werkzeuge, nie weniger Kontext, nur ab der Hälfte",
      all(x["model"] not in ("rotbillig", "ohnewerkzeug", "kurz", "knapp")
          for x in [kp.saving_hint([m for m in models if m["id"] != "klein"], "gross", True, "yellow") or {"model": "-"}])
      and kp.saving_hint([models[0], models[3], models[4], models[5], models[6]], "gross", True, "yellow") is None)
check("... ohne Sicht braucht der Assistent keine Werkzeuge",
      kp.saving_hint([models[0], models[4]], "gross", False, "yellow")["model"] == "ohnewerkzeug")
check("... höchstens die Ampel des Gesprächs",
      kp.saving_hint([M("gross", "red", 2, 8), M("gelb", "yellow", 0.1, 0.1)], "gross", False, "green") is None)
check("... ohne Punkte oder ohne Farbe des bisherigen Modells kein Hinweis",
      kp.saving_hint([models[-1], models[1]], "ohne", True, "yellow") is None
      and kp.saving_hint([dict(models[0], light=""), models[1]], "gross", True, "yellow") is None
      and kp.saving_hint(models, "gibtsnicht", True, "yellow") is None)

# ------------------------------------------------------------------ Mein Verbrauch
tmp = tempfile.mkdtemp(prefix="kp-")
pa_dir, pb_dir = os.path.join(tmp, "a"), os.path.join(tmp, "b")
kp.record(pa_dir, "hilfe", "Hilfe", "gross", {"in": 100, "out": 50, "points": 2.5}, datetime(2026, 12, 3))
kp.record(pa_dir, "hilfe", "Hilfe", "klein", {"in": 10, "out": 5, "points": None}, datetime(2026, 12, 19))
kp.record(pa_dir, "doku", "", "gross", {"in": 1, "out": 1, "points": 4}, datetime(2026, 11, 30))
kp.record(pb_dir, "hilfe", "Hilfe", "gross", {"in": 1, "out": 1, "points": 100}, datetime(2026, 12, 19))
r = kp.report(pa_dir, datetime(2026, 12, 19))
check("Verbrauch: Summe, Züge ohne Punkte, Token",
      r["total"]["points"] == 6.5 and r["total"]["calls"] == 3 and r["total"]["without"] == 1 and r["total"]["in"] == 111, r["total"])
check("Verbrauch: je Tag und je Monat",
      [d["key"] for d in r["days"]] == ["2026-11-30", "2026-12-03", "2026-12-19"]
      and {m["key"]: m["points"] for m in r["months"]} == {"2026-11": 4, "2026-12": 2.5}, r)
ra = {x["key"]: x for x in r["assistants"]}
check("Verbrauch: je Assistent mit Titel, dieser Monat und insgesamt",
      ra["hilfe"]["title"] == "Hilfe" and ra["hilfe"]["month"] == 2.5 and ra["doku"]["month"] == 0
      and ra["doku"]["points"] == 4 and ra["doku"]["title"] == "doku", ra)
rm = {x["key"]: x for x in r["models"]}
check("Verbrauch: je Modell", rm["gross"]["points"] == 6.5 and rm["klein"]["without"] == 1, rm)
check("Verbrauch: Person B steht nur in ihrer eigenen Datei", kp.report(pb_dir)["total"]["points"] == 100)
check("Verbrauch: leer, wenn nichts da ist", kp.report(os.path.join(tmp, "c"))["total"]["calls"] == 0)
raw = open(os.path.join(pa_dir, kp.LEDGER), encoding="utf-8").read()
check("Verbrauch: keine Frage, keine Antwort in der Datei, nur Zahlen und Namen",
      set(json.loads(raw)) == {"v", "days", "titles"})
old = kp.KEEP_DAYS
kp.KEEP_DAYS = 2
kp.record(pa_dir, "hilfe", "", "gross", {"points": 1}, datetime(2026, 12, 20))
kp.KEEP_DAYS = old
check("Verbrauch: alte Tage fallen weg (KEEP_DAYS)",
      sorted(json.load(open(os.path.join(pa_dir, kp.LEDGER), encoding="utf-8"))["days"]) == ["2026-12-19", "2026-12-20"])
shutil.rmtree(tmp, ignore_errors=True)

# ------------------------------------------------------------------ nachgebautes KI-Gateway
SCRIPT = []        # je Modellzug: (usage oder None, Satzkopf)
BODIES = []        # Rümpfe an /chat/completions
MODELS_GETS = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, status, doc, headers=()):
        data = json.dumps(doc).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/v1/models":
            MODELS_GETS.append(1)
            return self.reply(200, {"object": "list", "data": [
                {"id": "standard", "oaap_light": "yellow", "oaap_points_in": 2, "oaap_points_out": 8,
                 "oaap_tools": True, "oaap_context": 8000},
                {"id": "klein", "oaap_light": "green", "oaap_points_in": 0.5, "oaap_points_out": 1.5,
                 "oaap_points_in_min": 0.2, "oaap_points_out_min": 0.2, "oaap_tools": True, "oaap_context": 32000},
                {"id": "rotbillig", "oaap_light": "red", "oaap_points_in": 0.1, "oaap_points_out": 0.1},
                {"id": "ohne", "oaap_light": "green"}]})
        if self.path == "/v1/usage":
            return self.reply(200, {"ceiling": "yellow"})
        self.reply(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path == "/v1/chat/completions":
            BODIES.append(body)
            usage, rate = SCRIPT.pop(0) if SCRIPT else ({"prompt_tokens": 1000, "completion_tokens": 500,
                                                         "oaap_points": 6}, "in=2, out=8, factor=1")
            doc = {"choices": [{"message": {"role": "assistant", "content": "Antwort " + str(len(BODIES))}}]}
            if usage is not None:
                doc["usage"] = usage
            return self.reply(200, doc, [("X-OAAP-Points-Rate", rate)] if rate else [])
        self.reply(404, {})


fake = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=fake.serve_forever, daemon=True).start()
DATA = tempfile.mkdtemp(prefix="chat-kp-")
os.environ.update({
    "CHAT_DATA_DIR": DATA, "OAAP_DESTINATION_KI_URL": f"http://127.0.0.1:{fake.server_address[1]}/v1/",
    "CHAT_ASSISTANT": json.dumps({"id": "hilfe", "title": "Hilfe", "system": "Du hilfst.", "model": "standard"}),
})
for k in ("OAAP_MCP_CLIENT_KEY", "OAAP_MCP_CLIENT_URL", "OAAP_AI_CLIENT_KEY", "OAAP_AI_CLIENT_URL"):
    os.environ.pop(k, None)
import app  # noqa: E402

srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"


def req(method, path, body=None, person="anna", roles="user"):
    h = {"Content-Type": "application/json", "X-OAAP-User-Id": "id-" + person, "X-OAAP-User": person,
         "X-OAAP-Roles": roles, "X-OAAP-User-Assertion": "ZS-" + person}
    r = urllib.request.Request(BASE + path, method=method, headers=h,
                               data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


check("App: Assistent aus CHAT_ASSISTANT gültig", app.SETUP_ERRORS == [], app.SETUP_ERRORS)
st, r = req("GET", "/api/models")
mm = {m["id"]: m for m in r.get("models", [])}
check("/api/models: typische Antwort, Spanne, Werkzeuge, Kontext",
      mm["standard"]["typical"] == 5 and mm["klein"]["typical"] == 1 and mm["klein"]["typical_min"] == 0.2
      and mm["klein"]["tools"] is True and mm["ohne"]["typical"] is None, r)

_, c = req("POST", "/api/conv", {"assistant": "hilfe"})
cid = c["id"]
check("neues Gespräch: noch kein Verbrauch, kein Hinweis, kein eigenes Modell",
      c["usage"] is None and c["saving"] is None and c["model"] == "", c)
n_models = len(MODELS_GETS)
st, r = req("POST", f"/api/conv/{cid}/send", {"text": "Frage 1"})
last = r["messages"][-1]
check("Antwort: Punkte, Token und Faktor unter der Antwort",
      st == 200 and r["state"] == "done" and last["usage"] == {"points": 6, "in": 1000, "out": 500, "steps": 1,
                                                               "without": 0, "factor": 1}, r)
check("Gespräch: Summe im Kopf", r["usage"]["points"] == 6, r["usage"])
check("Spar-Hinweis nach der ersten Antwort mit Punkten: klein (grün, Werkzeuge, mehr Kontext, 1 statt 5)",
      r["saving"] and r["saving"]["model"] == "klein" and r["saving"]["typical"] == 1
      and r["saving"]["from_typical"] == 5 and r["saving"]["index"] == 1, r["saving"])
check("... und nichts gewechselt: der Zug ging an das Modell des Assistenten",
      BODIES[-1]["model"] == "standard" and r["model"] == "", BODIES[-1]["model"])
n_models = len(MODELS_GETS)
st, r = req("POST", f"/api/conv/{cid}/send", {"text": "Frage 2"})
check("Hinweis nur einmal je Gespräch: keine neue Modellliste beim zweiten Zug",
      len(MODELS_GETS) == n_models and r["usage"]["points"] == 12 and r["saving"]["index"] == 1, (len(MODELS_GETS), n_models))

st, r = req("POST", f"/api/conv/{cid}/model", {"model": "rotbillig"})
check("Wechsel: eine Ampel über der des Gesprächs (grün) wird abgelehnt", st == 409, (st, r))
st, r = req("POST", f"/api/conv/{cid}/model", {"model": "gibtsnicht"})
check("Wechsel: ein Modell, das der Chat nicht erreicht, wird abgelehnt", st == 400, (st, r))
st, r = req("POST", f"/api/conv/{cid}/model", {"model": 5})
check("Wechsel: nur Text", st == 400, (st, r))
st, r = req("POST", f"/api/conv/{cid}/model", {"model": "klein"})
check("Wechsel per Klick: Modell des Gesprächs, Hinweis weg", st == 200 and r["model"] == "klein" and r["saving"] is None, r)
SCRIPT.append(({"prompt_tokens": 100, "completion_tokens": 100, "oaap_points": 0.2}, "in=0.5, out=1.5, factor=1"))
st, r = req("POST", f"/api/conv/{cid}/send", {"text": "Frage 3"})
check("... der nächste Zug geht an das gewählte Modell", BODIES[-1]["model"] == "klein" and r["usage"]["points"] == 12.2, r["usage"])
conv_file = json.load(open(os.path.join(DATA, "people", "id-anna", cid + ".json"), encoding="utf-8"))
check("... die Antwort nennt das Modell, das wirklich gefragt wurde", conv_file["messages"][-1]["model"] == "klein")
st, r = req("GET", f"/api/light?conv={cid}")
check("... die Ampel-Auskunft zeigt das Modell des Gesprächs", r["model"]["id"] == "klein" and r["model"]["light"] == "green", r)
st, r = req("POST", f"/api/conv/{cid}/model", {"model": ""})
check("zurück zum Modell des Assistenten", st == 200 and r["model"] == "", r)

SCRIPT.append(({"prompt_tokens": 10, "completion_tokens": 10}, "in=2, out=8, factor=1"))
st, r = req("POST", f"/api/conv/{cid}/send", {"text": "Frage 4"})
check("ohne oaap_points: „ohne Punkte“, Token stehen da, Summe unverändert",
      r["messages"][-1]["usage"]["points"] is None and r["messages"][-1]["usage"]["in"] == 10
      and r["usage"]["points"] == 12.2 and r["usage"]["without"] == 1, r["messages"][-1])
SCRIPT.append((None, ""))
st, r = req("POST", f"/api/conv/{cid}/send", {"text": "Frage 5"})
check("ohne usage: keine Zeile unter der Antwort", "usage" not in r["messages"][-1], r["messages"][-1])
SCRIPT.append(({"prompt_tokens": 10, "completion_tokens": 10, "oaap_points": -50}, "in=2, out=8, factor=1"))
st, r = req("POST", f"/api/conv/{cid}/send", {"text": "Frage 6"})
check("Köder: negative Punkte vom Gateway zählen nicht", r["messages"][-1]["usage"]["points"] is None
      and r["usage"]["points"] == 12.2, r["usage"])

# Hinweis ausblenden in einem zweiten Gespräch
_, c2 = req("POST", "/api/conv", {"assistant": "hilfe"})
st, r = req("POST", f"/api/conv/{c2['id']}/send", {"text": "x"})
st, r = req("POST", f"/api/conv/{c2['id']}/model", {"dismiss": True})
check("„Nein, danke“ blendet den Hinweis aus und wechselt nichts", st == 200 and r["saving"] is None and r["model"] == "", r)
st, r = req("GET", f"/api/conv/{c2['id']}")
check("... auch nach neuem Laden", r["saving"] is None, r)

# Ein Gespräch ohne Punkte bekommt keinen Hinweis
_, c3 = req("POST", "/api/conv", {"assistant": "hilfe"})
n_models = len(MODELS_GETS)
SCRIPT.append(({"prompt_tokens": 10, "completion_tokens": 10}, ""))
st, r = req("POST", f"/api/conv/{c3['id']}/send", {"text": "x"})
check("ohne Punkte kein Spar-Hinweis und keine Modellliste", r["saving"] is None and len(MODELS_GETS) == n_models, r)

# Mein Verbrauch
st, r = req("GET", "/api/usage")
check("Mein Verbrauch (anna): alle Züge, mit und ohne Punkte",
      st == 200 and r["total"]["points"] == 18.2 and r["total"]["calls"] == 7 and r["total"]["without"] == 3, r["total"])
rm = {x["key"]: x for x in r["models"]}
check("... je Modell und je Assistent", rm["standard"]["points"] == 18 and rm["klein"]["points"] == 0.2
      and r["assistants"][0]["title"] == "Hilfe", r)
st, r = req("GET", "/api/usage", person="bert")
check("Mein Verbrauch (bert): nur seiner, also nichts", st == 200 and r["total"]["calls"] == 0, r["total"])
st, r = req("GET", "/api/usage?person=id-anna", person="bert", roles="tenant_admin")
check("Köder: auch ein tenant_admin liest mit ?person= nur den eigenen", r["total"]["calls"] == 0, r["total"])
st, r = req("GET", "/api/conv/" + cid, person="bert")
check("... und kein fremdes Gespräch", st == 404)
st, s = req("GET", "/api/state")
check("Die Datei des Verbrauchs ist kein Gespräch in der Leiste",
      len(s["conversations"]) == 3 and os.path.exists(os.path.join(DATA, "people", "id-anna", kp.LEDGER)), s["conversations"])
raw = open(os.path.join(DATA, "people", "id-anna", kp.LEDGER), encoding="utf-8").read()
check("... und sie enthält keine Frage und keine Antwort", "Frage" not in raw and "Antwort" not in raw, raw[:200])
check("Kein Punkt geht ans Modell: der Rumpf an /chat/completions trägt keine eigenen Vermerke",
      all("usage" not in json.dumps(b["messages"]) for b in BODIES), None)

page = open(os.path.join(HERE, "page.html"), encoding="utf-8").read()
check("Seite: Punkte unter der Antwort, Hinweis, Mein Verbrauch, Modell-Chip",
      all(x in page for x in ("function ptsNode", "function savingCard", "#verbrauch", 'id="modelchip"',
                              "Mein Verbrauch", "ohne KI-Punkte", "KI-Punkte je Antwort")))
check("Version 0.36.0 in App und Manifest", app.VERSION == "0.36.0"
      and "version: 0.36.0" in open(os.path.join(HERE, "oaap-app.yaml"), encoding="utf-8").read())
check("Dockerfile kopiert kipunkte.py", "kipunkte.py" in open(os.path.join(HERE, "Dockerfile"), encoding="utf-8").read())

srv.shutdown()
fake.shutdown()
shutil.rmtree(DATA, ignore_errors=True)
print(f"\n{sum(RESULTS)} von {len(RESULTS)} bestanden")
sys.exit(0 if all(RESULTS) else 1)
