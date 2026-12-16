#!/usr/bin/env python3
"""Das Gateway von außen — die Konformitätsliste der Spec, Punkt für Punkt.

Gespielt wird gegen eine **Papier-Bezugsquelle**: ein kleiner Server,
der sich OpenAI-kompatibel verhält und auf Ansage ausfällt. Kein Netz
nach draußen, kein Docker, kein Modell.

Abgedeckt sind die zehn Prüfungen aus `oaap.ai.gateway` §9 — die
wichtigste davon ist Nummer 7: **in keiner Datei steht ein Prompt.**
Der Test schreibt dafür einen unverwechselbaren Satz durch das Gateway
und durchsucht anschließend alles, was auf der Platte gelandet ist.

Run: python3 apps/ai-gateway/test_gateway.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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


# --------------------------------------------------------- Papier-Bezugsquelle

GEHEIM = "upstream-zugangsdaten-streng-geheim"
PROMPT = "Zitronenfalter-Kennsatz-4711 bitte nicht protokollieren"

class Fake:
    """Zählt Aufrufe, sieht die Kopfzeilen, kann auf Ansage scheitern."""
    calls = []
    fail_times = 0
    support_usage = True
    delay = 0.0
    reject = None   # (Status, Rumpf): die Quelle lehnt ab (0.18.1)


class FakeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        Fake.calls.append({"path": self.path, "body": None,
                           "auth": self.headers.get("Authorization", "")})
        if self.path != "/v1/models":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        payload = json.dumps({"object": "list", "data": [
            {"id": "klein"}, {"id": "fern-modell"}, {"id": "eu-modell"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        Fake.calls.append({"path": self.path, "body": body,
                           "auth": self.headers.get("Authorization", "")})
        if Fake.delay:
            time.sleep(Fake.delay)
        if Fake.reject:
            code, payload = Fake.reject
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if Fake.fail_times > 0:
            Fake.fail_times -= 1
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if body.get("stream_options") and not Fake.support_usage:
            payload = json.dumps({"error": {"message": "stream_options unbekannt"}}).encode()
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
            lines = [b'data: {"choices":[{"delta":{"content":"Hal"}}]}\n\n',
                     b'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n']
            if Fake.support_usage and body.get("stream_options"):
                lines.append(b'data: {"usage":{"prompt_tokens":11,"completion_tokens":5}}\n\n')
            lines.append(b"data: [DONE]\n\n")
            for line in lines:
                self.wfile.write(b"%x\r\n" % len(line) + line + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
            return
        doc = {"id": "x", "choices": [{"message": {"role": "assistant", "content": "Hallo"}}],
               "usage": {"prompt_tokens": 11, "completion_tokens": 5}}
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

# --------------------------------------------------------------- Gateway starten

TMP = tempfile.mkdtemp(prefix="aigw-test-")
os.environ["AIGW_DATA_DIR"] = TMP
os.environ["AIGW_SUPPLIERS"] = (
    f"lokal={FAKE_URL} light=green\n"
    f"eusrc={FAKE_URL} light=yellow\n"
    f"fern={FAKE_URL} light=red")
os.environ["AIGW_SUPPLIER_KEYS"] = f"fern={GEHEIM}"
os.environ["AIGW_ALIASES"] = ("chat-default = fern:fern-modell, eusrc:eu-modell\n"
                              "nur-lokal = lokal:klein\n"
                              "nur-fern = fern:fern-modell")
os.environ["AIGW_TIMEOUT_SECONDS"] = "20"
os.environ["AIGW_PARALLEL_WAIT_SECONDS"] = "0.6"
# Mit Hauptschlüssel: Der Lauf spielt den Normalfall nach dem Update auf
# 0.4 — die Konfiguration wird beim Start einmal übernommen, danach gilt
# die Datenbank. Den gesperrten Fall prüft test_catalog.py.
os.environ["AIGW_MASTER_KEY"] = "test-hauptschluessel-0123456789abcdef"
GEHEIM2 = "zweites-geheimnis-aus-dem-formular"

import app  # noqa: E402  (liest die Konfiguration beim Import)
import catalog  # noqa: E402
import store  # noqa: E402

gw = start(app.Handler)
BASE = f"http://127.0.0.1:{gw.server_address[1]}"


def call(path, method="GET", key=None, body=None, admin=False, form=None, extra=None):
    data, headers = None, dict(extra or {})
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if form is not None:
        data = form.encode()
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


# ------------------------------------------------------------------- Prüfungen

print("-- Gesundheit und Grundgerüst")
status, body, _ = call("/healthz")
check("Gesundheitspfad ohne Schlüssel", status == 200 and json.loads(body)["status"] == "ok")

print("\n-- §9.1 dieselbe Antwort für fehlend, unbekannt und widerrufen")
a = call("/v1/models")
b = call("/v1/models", key="sk-oaap-erfunden")
key_weg, _ = store.issue(app.DB, "gleich-weg", "test")
store.revoke(app.DB, "gleich-weg", "test")
c = call("/v1/models", key=key_weg)
check("dreimal 403", (a[0], b[0], c[0]) == (403, 403, 403), (a[0], b[0], c[0]))
check("dreimal derselbe Wortlaut", a[1] == b[1] == c[1], (a[1], c[1]))
check("die Antwort verrät nichts über den Grund",
      b"widerrufen" not in a[1] and b"unbekannt" not in a[1], a[1])

print("\n-- Schlüssel ausstellen (Betreiber-Sicht)")
status, body, _ = call("/issue", "POST", admin=True,
                       form="label=laptop&owner=J%C3%B6rg&ceiling=yellow"
                            "&aliases=chat-default%2Cnur-lokal&budget=0&rate=0")
check("Ausstellen antwortet mit einer Seite", status == 200)
text = body.decode("utf-8")
check("der Wert wird genau einmal gezeigt", store.KEY_PREFIX in text)
KEY = text.split(store.KEY_PREFIX)[1].split("<")[0].strip()
KEY = store.KEY_PREFIX + KEY
check("Etikett steht in der Prüfspur",
      any(r["action"] == "key.issue" and r["subject"] == "laptop" for r in store.audit(app.DB)))
status, body, _ = call("/", admin=True)
check("die Seite zeigt den Wert danach nicht mehr", KEY not in body.decode("utf-8"))
check("und auch nicht die Zugangsdaten der Quelle", GEHEIM not in body.decode("utf-8"))

print("\n-- §9.3 /v1/models nennt Aliasse, keine Modelle und keine Quellen")
status, body, _ = call("/v1/models", key=KEY)
doc = json.loads(body)
names = sorted(m["id"] for m in doc["data"])
check("nur die erlaubten Aliasse", names == ["chat-default", "nur-lokal"], names)
check("kein Modellname der Quelle", "fern-modell" not in body.decode())
check("kein Quellenname", "eusrc" not in body.decode() and "fern" not in body.decode())

print("\n-- 0.8.0 (L26): Modellnamen eines Schlüssels ändern, das Geheimnis bleibt")
status, body, _ = call("/schluessel", admin=True)
check("die Schlüsselliste öffnet den Schlüssel auf seiner Seite",
      'href="schluessel?etikett=laptop"' in body.decode("utf-8") and 'action="key-aliases"' not in body.decode("utf-8"))
status, body, _ = call("/schluessel?etikett=laptop", admin=True)
check("die Schlüsselseite bietet „Modellnamen ändern“ an",
      "Modellnamen ändern" in body.decode("utf-8") and 'action="key-aliases"' in body.decode("utf-8"))
status, body, _ = call("/key-aliases", "POST", admin=True, form="label=laptop&alias=nur-lokal")
check("die Seite bestätigt die Änderung", "geändert" in body.decode("utf-8"), body[-300:])
status, body, _ = call("/v1/models", key=KEY)
check("ab der nächsten Anfrage: nur noch nur-lokal, mit demselben Geheimnis",
      status == 200 and [m["id"] for m in json.loads(body)["data"]] == ["nur-lokal"], body[:200])
status, body, _ = call("/v1/chat/completions", "POST", key=KEY,
                       body={"model": "chat-default", "messages": [{"role": "user", "content": "x"}]})
check("chat-default ist jetzt abgelehnt, mit den erlaubten Namen",
      status == 400 and "nur-lokal" in body.decode("utf-8"), (status, body[:200]))
eintrag = [r for r in store.audit(app.DB) if r["action"] == "key.aliases"]
check("die Prüfspur nennt alt und neu",
      eintrag and eintrag[0]["subject"] == "laptop" and "chat-default,nur-lokal" in eintrag[0]["detail"]
      and eintrag[0]["detail"].endswith("→ nur-lokal"), [dict(r) for r in eintrag])
status, body, _ = call("/key-aliases", "POST", admin=True, form="label=laptop&alias=gibts-nicht")
check("ein unbekannter Name wird abgelehnt, nichts geändert",
      "gibt es nicht" in body.decode("utf-8")
      and [r for r in store.keys(app.DB) if r["label"] == "laptop"][0]["aliases"] == "nur-lokal")
status, _, _ = call("/key-aliases", "POST", admin=False, form="label=laptop&alias=chat-default")
check("Modellnamen ändern bleibt der Serververwaltung vorbehalten", status == 403, status)
status, body, _ = call("/key-aliases", "POST", admin=True, form="label=gleich-weg&alias=nur-lokal")
check("ein widerrufener Schlüssel bekommt keine neuen Modellnamen", "widerrufen" in body.decode("utf-8"))
call("/key-aliases", "POST", admin=True, form="label=laptop&alias=chat-default&alias=nur-lokal")
status, body, _ = call("/v1/models", key=KEY)
check("zurück auf beide",
      sorted(m["id"] for m in json.loads(body)["data"]) == ["chat-default", "nur-lokal"], body[:200])

print("\n-- §9.6a die Ampel ist die schlechteste erreichbare Farbe")
by_id = {m["id"]: m for m in doc["data"]}
check("nur-lokal ist grün", by_id["nur-lokal"]["oaap_light"] == "green", by_id["nur-lokal"])
check("chat-default ist für diesen Schlüssel gelb (die Obergrenze schneidet rot ab)",
      by_id["chat-default"]["oaap_light"] == "yellow", by_id["chat-default"])
check("die Datenregel steht dabei",
      "personenbezogen" in by_id["chat-default"]["oaap_data_rule"].lower(),
      by_id["chat-default"]["oaap_data_rule"])

key_rot, _ = store.issue(app.DB, "darf-rot", "test", ceiling="red")
_, body_rot, _ = call("/v1/models", key=key_rot)
rot = {m["id"]: m for m in json.loads(body_rot)["data"]}
check("derselbe Alias ist ROT, sobald das Ausweichen nach rot möglich ist",
      rot["chat-default"]["oaap_light"] == "red", rot["chat-default"])
check("und ein rein grüner Alias bleibt grün",
      rot["nur-lokal"]["oaap_light"] == "green", rot["nur-lokal"])

print("\n-- §9.6b Freigabe für personenbezogene Daten heißt: nie rot")
Fake.calls.clear()
key_pbd, _ = store.issue(app.DB, "mit-pbd", "test", ceiling="red", personal_data=True)
status, body, _ = call("/v1/chat/completions", "POST", key=key_pbd,
                       body={"model": "nur-fern", "messages": []})
check("rot wird verweigert, obwohl die Obergrenze rot ist", status == 503, status)
check("die Quelle wurde nicht angefasst", Fake.calls == [], Fake.calls)
check("und die Antwort sagt, warum", "personenbezogen" in body.decode(), body)
_, body_pbd, _ = call("/v1/models", key=key_pbd)
namen = [m["id"] for m in json.loads(body_pbd)["data"]]
check("ein rein roter Alias wird so einem Schlüssel gar nicht erst angeboten",
      "nur-fern" not in namen, namen)
check("die erreichbaren bleiben in der Liste",
      "chat-default" in namen and "nur-lokal" in namen, namen)
status, _, _ = call("/v1/chat/completions", "POST", key=key_pbd,
                    body={"model": "chat-default", "messages": []})
check("gelb geht weiterhin", status == 200, status)

print("\n-- §9.2 ein nicht erlaubter Alias wird mit der Liste abgelehnt")
status, body, _ = call("/v1/chat/completions", "POST", key=KEY,
                       body={"model": "nur-fern", "messages": []})
check("400 statt stiller Ersetzung", status == 400, status)
check("die Antwort nennt, was erlaubt ist",
      "chat-default" in body.decode() and "nur-lokal" in body.decode(), body)

print("\n-- Der Normalfall, und die Klassen-Ordnung dahinter")
Fake.calls.clear()
status, body, _ = call("/v1/chat/completions", "POST", key=KEY,
                       body={"model": "chat-default",
                             "messages": [{"role": "user", "content": PROMPT}]})
check("200 vom Gateway", status == 200, status)
check("eine Anfrage an die Quelle", len(Fake.calls) == 1, Fake.calls)
check("eu wurde gewählt, obwohl fern zuerst aufgeführt war",
      Fake.calls[0]["body"]["model"] == "eu-modell", Fake.calls[0]["body"]["model"])
check("der Alias wurde durch das Modell der Quelle ersetzt",
      "chat-default" not in json.dumps(Fake.calls[0]["body"]))
# Die Papier-Quelle nimmt jeden Pfad an — genau deshalb blieb `/v1/v1/…`
# bis 0.4.0 unentdeckt. Echte Quellen antworten darauf mit 404.
check("die Quelle wird unter /v1/chat/completions gefragt, nicht /v1/v1/…",
      Fake.calls[0]["path"] == "/v1/chat/completions", Fake.calls[0]["path"])
import relay  # noqa: E402
check("eine Basis ohne /v1 bekommt den Pfad unverändert",
      relay.upstream_url("http://h:1", "/v1/embeddings") == "http://h:1/v1/embeddings")
rows = store.recent(app.DB, limit=1)
check("die Messzeile nennt die tatsächlich benutzte Quelle",
      rows[0]["supplier"] == "eusrc" and rows[0]["model"] == "eu-modell", dict(rows[0]))
check("Token-Zahlen übernommen", (rows[0]["in_tokens"], rows[0]["out_tokens"]) == (11, 5))

print("\n-- §9.10 Zugangsdaten fließen nur nach oben, nie nach unten")
Fake.calls.clear()
key_fern, _ = store.issue(app.DB, "mit-fern", "test", ceiling="red")
status, body, headers = call("/v1/chat/completions", "POST", key=key_fern,
                             body={"model": "nur-fern", "messages": []})
check("die Quelle sieht ihre eigenen Zugangsdaten",
      Fake.calls[0]["auth"] == "Bearer " + GEHEIM, Fake.calls[0]["auth"])
check("der Verbraucher sieht sie nicht", GEHEIM not in body.decode())
check("und auch in keiner Kopfzeile", GEHEIM not in json.dumps(headers))

print("\n-- Ausweichen nur innerhalb der Gruppe, und es steht in der Messzeile")
# Braucht einen Schlüssel, der beide Klassen der Gruppe darf — sonst gibt
# es gar keine zweite Quelle, zu der ausgewichen werden könnte.
key_alle, _ = store.issue(app.DB, "alle-farben", "test", ceiling="red")
Fake.calls.clear()
Fake.fail_times = 1                      # die erste Quelle fällt aus
status, body, _ = call("/v1/chat/completions", "POST", key=key_alle,
                       body={"model": "chat-default", "messages": []})
check("die Antwort kommt trotzdem", status == 200, status)
check("zwei Versuche", len(Fake.calls) == 2, len(Fake.calls))
rows = store.recent(app.DB, limit=1)
check("die zweite Quelle steht in der Messzeile", rows[0]["supplier"] == "fern", dict(rows[0]))

print("\n-- §9.6 eine verbotene Farbe wird nicht heimlich benutzt")
Fake.calls.clear()
key_gruen, _ = store.issue(app.DB, "nur-gruen", "test", ceiling="green")
status, body, _ = call("/v1/chat/completions", "POST", key=key_gruen,
                       body={"model": "chat-default", "messages": []})
check("503 statt Ausweichen über die Ampelgrenze", status == 503, status)
check("keine Anfrage an die Quelle", Fake.calls == [], Fake.calls)
check("die Antwort nennt die Obergrenze", "Obergrenze" in body.decode(), body)

print("\n-- §9.5 Budget: 429, und die Quelle wird nicht angefasst")
Fake.calls.clear()
key_arm, _ = store.issue(app.DB, "knapp", "test", ceiling="yellow", budget_tokens=10)
call("/v1/chat/completions", "POST", key=key_arm,
     body={"model": "chat-default", "messages": []})          # verbraucht 16
status, body, headers = call("/v1/chat/completions", "POST", key=key_arm,
                             body={"model": "chat-default", "messages": []})
check("die zweite Anfrage wird abgewiesen", status == 429, status)
check("die Quelle wurde nur einmal gefragt", len(Fake.calls) == 1, len(Fake.calls))
check("kein Retry-After, weil Warten nicht hilft", "Retry-After" not in headers, headers)

print("\n-- Rate-Limit: das ist die andere Art von 429")
key_lang, _ = store.issue(app.DB, "langsam", "test", ceiling="yellow", rate_per_min=1)
call("/v1/chat/completions", "POST", key=key_lang, body={"model": "chat-default", "messages": []})
status, body, headers = call("/v1/chat/completions", "POST", key=key_lang,
                             body={"model": "chat-default", "messages": []})
check("zweite Anfrage in derselben Minute: 429", status == 429, status)
check("hier hilft Warten, also steht Retry-After dabei", "Retry-After" in headers, headers)

print("\n-- 0.16 Gleichzeitige Anfragen je Schlüssel")
key_par, _ = store.issue(app.DB, "einzeln", "test", ceiling="yellow", parallel_max=1)
check("die Grenze steht am Schlüssel",
      store.keys(app.DB) and [r for r in store.keys(app.DB) if r["label"] == "einzeln"][0]["parallel_max"] == 1)


def parallel_pair(delay):
    """Zwei Anfragen fast zugleich; die zweite startet, während die erste läuft."""
    Fake.delay = delay
    first = {}

    def run():
        first["r"] = call("/v1/chat/completions", "POST", key=key_par,
                          body={"model": "chat-default", "messages": []})
    th = threading.Thread(target=run)
    th.start()
    time.sleep(0.15)
    started = time.monotonic()
    second = call("/v1/chat/completions", "POST", key=key_par,
                  body={"model": "chat-default", "messages": []})
    waited = time.monotonic() - started
    th.join()
    Fake.delay = 0.0
    return first["r"], second, waited


one, two, waited = parallel_pair(1.5)
check("die erste Anfrage läuft durch", one[0] == 200, one[0])
check("die zweite bekommt nach kurzem Warten 429",
      two[0] == 429 and json.loads(two[1])["error"]["code"] == "too_many_parallel", two[:2])
check("sie hat ungefähr die Wartezeit gewartet", 0.5 <= waited < 1.4, waited)
check("Retry-After 1, weil ein Platz bald frei wird", two[2].get("Retry-After") == "1", two[2])
one, two, waited = parallel_pair(0.4)
check("endet die erste innerhalb der Wartezeit, kommt die zweite durch",
      one[0] == 200 and two[0] == 200, (one[0], two[0]))
check("nach dem Ende zählt nichts mehr", app.GATE.running(
      [r for r in store.keys(app.DB) if r["label"] == "einzeln"][0]["id"]) == 0)
key_frei, _ = store.issue(app.DB, "ohne-grenze", "test", ceiling="yellow")
Fake.delay = 0.8
results = []
threads = [threading.Thread(target=lambda: results.append(call(
    "/v1/chat/completions", "POST", key=key_frei,
    body={"model": "chat-default", "messages": []})[0])) for _ in range(3)]
for th in threads:
    th.start()
for th in threads:
    th.join()
Fake.delay = 0.0
check("ohne Grenze laufen drei zugleich durch", results == [200, 200, 200], results)
status, body, _ = call("/schluessel?etikett=einzeln", admin=True)
check("die Schlüsselseite zeigt die Grenze",
      "Gleichzeitig" in body.decode() and "höchstens 1" in body.decode(), status)
status, body, _ = call("/issue", "POST", admin=True,
                       form="label=par-form&ceiling=yellow&budget=0&rate=0&parallel=3")
check("das Formular stellt mit Grenze aus", status == 200 and
      [r for r in store.keys(app.DB) if r["label"] == "par-form"][0]["parallel_max"] == 3)
status, body, _ = call("/kohorten", admin=True)
check("die Kohorte schlägt 2 je Teilnehmer vor", 'name="parallel"' in body.decode()
      and 'value="2"' in body.decode(), status)

print("\n-- Strom: durchgereicht, gezählt, nicht gepuffert")
Fake.calls.clear()
status, body, headers = call("/v1/chat/completions", "POST", key=KEY,
                             body={"model": "chat-default", "stream": True,
                                   "messages": [{"role": "user", "content": PROMPT}]})
check("200 mit Ereignisstrom", status == 200 and "event-stream" in headers.get("Content-Type", ""),
      headers)
check("der Inhalt kommt an", b"Hal" in body and b"[DONE]" in body, body[:80])
check("nach Token-Zahlen wurde gefragt", Fake.calls[0]["body"].get("stream_options"), Fake.calls[0]["body"])
rows = store.recent(app.DB, limit=1)
check("Token-Zahlen aus dem letzten Stück", (rows[0]["in_tokens"], rows[0]["out_tokens"]) == (11, 5),
      dict(rows[0]))

print("\n-- Strom bei einer Quelle ohne stream_options: einmal ohne, ehrlich vermerkt")
Fake.support_usage = False
Fake.calls.clear()
status, body, _ = call("/v1/chat/completions", "POST", key=KEY,
                       body={"model": "chat-default", "stream": True, "messages": []})
check("die Antwort kommt trotzdem", status == 200 and b"[DONE]" in body, status)
check("zweiter Versuch ohne stream_options",
      len(Fake.calls) == 2 and "stream_options" not in Fake.calls[1]["body"], Fake.calls)
rows = store.recent(app.DB, limit=1)
check("keine Zahlen geschätzt, sondern vermerkt",
      rows[0]["in_tokens"] is None and rows[0]["outcome"].startswith("ok_no"), dict(rows[0]))
Fake.support_usage = True

print("\n-- §9 Verbrauchssicht: jeder sieht seinen eigenen")
status, body, _ = call("/v1/usage", key=KEY)
mine = json.loads(body)
check("die eigene Summe", mine["key"] == "laptop" and mine["calls"] >= 3, mine["calls"])
check("Account und Mandant stehen dabei (heute default)",
      mine["account"] == "default" and mine["tenant"] == "default")
check("kein fremder Schlüssel in der Antwort", "knapp" not in body.decode())
check("die Obergrenze steht dabei", mine["ceiling"] == "yellow", mine.get("ceiling"))
check("jede Zeile nennt die Farbe, die tatsächlich geantwortet hat",
      all(r["light"] in ("green", "yellow", "red", "") for r in mine["recent"])
      and any(r["light"] == "yellow" for r in mine["recent"]),
      [r["light"] for r in mine["recent"]])

print("\n-- Betreiber-Sicht bleibt der Serververwaltung vorbehalten")
status, _, _ = call("/", admin=False)
check("ohne Rolle keine Seite", status == 403, status)
status, _, _ = call("/issue", "POST", admin=False, form="label=heimlich")
check("und auch kein Ausstellen", status == 403, status)
check("kein Schlüssel entstanden",
      not any(r["label"] == "heimlich" for r in store.keys(app.DB)))

print("\n-- RFC-0064 Kontext am Schlüssel: ausstellen mit allen Feldern")
status, body, _ = call("/issue", "POST", admin=True,
                       form="label=kurs-app&owner=Lars&account=acme&project=ADT-Kurs"
                            "&cost_center=KS-4711&application=webtop"
                            "&labels=kurs%3Dadt-2026-11%2C+kunde%3Dacme&ceiling=yellow")
text = body.decode("utf-8")
KEY_KURS = store.KEY_PREFIX + text.split(store.KEY_PREFIX)[1].split("<")[0].strip()
kurs = [r for r in store.keys(app.DB) if r["label"] == "kurs-app"][0]
check("alle vier Dimensionen und der Verantwortliche stehen am Schlüssel",
      (kurs["account"], kurs["project"], kurs["cost_center"], kurs["application"], kurs["owner"])
      == ("acme", "ADT-Kurs", "KS-4711", "webtop", "Lars"), dict(kurs))
check("die freien Etiketten sind gespeichert",
      json.loads(kurs["labels"]) == {"kurs": "adt-2026-11", "kunde": "acme"}, kurs["labels"])

print("\n-- RFC-0064 Bytes: genau das, was der Verbraucher schickt und bekommt")
anfrage = {"model": "chat-default", "messages": [{"role": "user", "content": "Bytes zählen"}]}
status, body, _ = call("/v1/chat/completions", "POST", key=KEY_KURS, body=anfrage)
rows = store.recent(app.DB, limit=1)
check("bytes_up = Länge des Anfragerumpfs",
      rows[0]["bytes_up"] == len(json.dumps(anfrage).encode()), (rows[0]["bytes_up"]))
check("bytes_down = Länge der Antwort", rows[0]["bytes_down"] == len(body),
      (rows[0]["bytes_down"], len(body)))
check("die Zeile trägt die Kopie des Kontexts",
      (rows[0]["ctx_cost_center"], rows[0]["ctx_application"], rows[0]["ctx_account"],
       rows[0]["ctx_source"]) == ("KS-4711", "webtop", "acme", "snapshot"), dict(rows[0]))
ZEILE_VORHER = rows[0]["id"]

stromanfrage = dict(anfrage, stream=True)
status, body, _ = call("/v1/chat/completions", "POST", key=KEY_KURS, body=stromanfrage)
rows = store.recent(app.DB, limit=1)
check("im Strom: bytes_down = was ankam, ohne Chunk-Rahmung",
      rows[0]["bytes_down"] == len(body) and len(body) > 0, (rows[0]["bytes_down"], len(body)))
check("im Strom: bytes_up = Anfragerumpf",
      rows[0]["bytes_up"] == len(json.dumps(stromanfrage).encode()), rows[0]["bytes_up"])

print("\n-- RFC-0064 §3 die Kontext-Kopie: eine Änderung verschiebt keine alten Zeilen")
status, body, _ = call("/context", "POST", admin=True,
                       form="label=kurs-app&owner=Lars&account=acme&project=ADT-Kurs"
                            "&cost_center=KS-9000&application=webtop"
                            "&labels=kurs%3Dadt-2026-11%2C+kunde%3Dacme")
check("die Seite bestätigt die Änderung", "geändert" in body.decode("utf-8"), status)
call("/v1/chat/completions", "POST", key=KEY_KURS, body=anfrage)
alt = app.DB.execute("SELECT * FROM usage WHERE id=?", (ZEILE_VORHER,)).fetchone()
neu = store.recent(app.DB, limit=1)[0]
check("die alte Zeile behält KS-4711", alt["ctx_cost_center"] == "KS-4711", alt["ctx_cost_center"])
check("die neue Zeile trägt KS-9000", neu["ctx_cost_center"] == "KS-9000", neu["ctx_cost_center"])
eintrag = [r for r in store.audit(app.DB) if r["action"] == "key.context"]
check("die Prüfspur nennt alten und neuen Wert",
      eintrag and "KS-4711" in eintrag[0]["detail"] and "KS-9000" in eintrag[0]["detail"]
      and eintrag[0]["actor"] == "joerg", [dict(r) for r in eintrag])
check("und nur das geänderte Feld", eintrag and "application" not in eintrag[0]["detail"],
      eintrag[0]["detail"] if eintrag else "")

print("\n-- RFC-0064 Etiketten: höchstens fünf, in der Form name=wert")
zuviel = "%2C".join(f"e{i}%3Dx" for i in range(6))
status, body, _ = call("/context", "POST", admin=True, form=f"label=kurs-app&labels={zuviel}")
check("sechs Etiketten werden abgelehnt, mit Grund", "Höchstens 5" in body.decode("utf-8"))
check("und nichts geändert",
      json.loads([r for r in store.keys(app.DB) if r["label"] == "kurs-app"][0]["labels"])
      == {"kurs": "adt-2026-11", "kunde": "acme"})
try:
    store.parse_labels("ohne-gleichheitszeichen")
    check("ein Etikett ohne = wird abgelehnt", False)
except ValueError:
    check("ein Etikett ohne = wird abgelehnt", True)
status, body, _ = call("/context", "POST", admin=True, form="label=gleich-weg&project=x")
check("ein widerrufener Schlüssel bekommt keinen neuen Kontext",
      "widerrufen" in body.decode("utf-8"))
status, _, _ = call("/context", "POST", admin=False, form="label=kurs-app&project=heimlich")
check("Kontext ändern bleibt der Serververwaltung vorbehalten", status == 403, status)

print("\n-- 0.7.1 Ausstellen: eine Ablehnung löscht nichts, bisherige Werte als Vorschlag")
status, body, _ = call("/issue", "POST", admin=True,
                       form="label=kurs-app&owner=Jana&project=Neu-Projekt&cost_center=KS-1"
                            "&aliases=chat-default&budget=500&rate=7&bis=2099-12-31"
                            "&ceiling=green&personal_data=1")
text = body.decode("utf-8")
check("doppeltes Etikett wird abgelehnt, mit ehrlichem Grund",
      "schon vergeben" in text and "für immer" in text and "Erst widerrufen" not in text)
check("das Formular kommt mit allen Eingaben zurück",
      all(s in text for s in ('value="kurs-app"', 'value="Jana"', 'value="Neu-Projekt"',
                              'value="chat-default"', 'value="500"', 'value="7"',
                              'value="2099-12-31"')), "")
check("auch Ampel und Freigabe bleiben gesetzt",
      'value="green" checked' in text and 'value="1" checked' in text)
status, body, _ = call("/schluessel", admin=True)
text = body.decode("utf-8")
check("die Seite schlägt benutzte Projekte vor",
      '<datalist id="ctx-project">' in text and '<option value="ADT-Kurs">' in text)
check("die Felder sind mit den Vorschlägen verbunden", 'list="ctx-project"' in text)
check("Etiketten bekommen keine Vorschläge (Freitext name=wert)", 'list="ctx-labels"' not in text)
check("ohne Ablehnung ist das Formular leer", 'name="label" type="text" required placeholder="laptop@joerg"\n        value=""' in text)

print("\n-- 0.7.1 abgelaufen oder widerrufen: neu ausstellen mit denselben Angaben")
store.issue(app.DB, "laptop@jana", "test", aliases=["chat-default"], ceiling="green",
            budget_tokens=900, rate_per_min=5, owner="Jana", project="ADT-Kurs",
            cost_center="KS-4711", expires="2099-01-01T00:00:00Z")
app.DB.execute("UPDATE keys SET created='2026-01-01T00:00:00Z', expires='2026-01-31T00:00:00Z' "
               "WHERE label='laptop@jana'")
app.DB.commit()
status, body, _ = call("/schluessel?etikett=laptop%40jana", admin=True)
text = body.decode("utf-8")
check("abgelaufener Schlüssel bietet „neu ausstellen“ an",
      "schluessel?neu_wie=laptop%40jana#ausstellen" in text)
status, body, _ = call("/schluessel?etikett=gleich-weg", admin=True)
check("auch der widerrufene", "neu_wie=gleich-weg" in body.decode("utf-8"))
status, body, _ = call("/schluessel?neu_wie=laptop%40jana", admin=True)
text = body.decode("utf-8")
check("Etikett: das nächste freie", 'value="laptop@jana-2"' in text)
check("Kontext, Aliasse und Grenzen übernommen",
      all(s in text for s in ('value="Jana"', 'value="ADT-Kurs"', 'value="KS-4711"',
                              'value="chat-default"', 'value="900"', 'value="5"')), "")
check("Ampel übernommen", 'value="green" checked' in text)
check("dieselbe Laufzeit ab heute (30 Tage)", f'value="{app._today_plus(30)}"' in text)
check("die Seite sagt, woher die Werte kommen", "Übernommen von" in text)
store.issue(app.DB, "laptop@jana-2", "test")
check("nächstes freies zählt weiter", app.next_label(store.keys(app.DB), "laptop@jana") == "laptop@jana-3")
check("aus -2 wird -3", app.next_label(store.keys(app.DB), "laptop@jana-2") == "laptop@jana-3")
status, body, _ = call("/schluessel?neu_wie=gibtsnicht", admin=True)
check("unbekannte Vorlage: klare Meldung", "gibt es nicht" in body.decode("utf-8"))
status, _, _ = call("/schluessel?neu_wie=laptop%40jana", admin=False)
check("neu ausstellen bleibt der Serververwaltung vorbehalten", status == 403, status)

print("\n-- RFC-0064 auch Ablehnungen tragen Bytes")
key_eng, _ = store.issue(app.DB, "eng", "test", budget_tokens=1)
call("/v1/chat/completions", "POST", key=key_eng, body=anfrage)            # verbraucht 16
status, body, _ = call("/v1/chat/completions", "POST", key=key_eng, body=anfrage)
rows = store.recent(app.DB, limit=1)
check("die Budget-Ablehnung zählt ihre Bytes",
      status == 429 and rows[0]["outcome"] == "budget"
      and rows[0]["bytes_down"] == len(body) and rows[0]["bytes_up"] > 0, dict(rows[0]))

print("\n-- RFC-0064 Kommandozeile: Kontext setzen und ändern")
import io, contextlib  # noqa: E401,E402
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    rc1 = app.cli(["key", "issue", "kopflos", "--cost-center", "KS-1", "--application", "n8n",
                   "--labels", "team=ops"])
    rc2 = app.cli(["key", "context", "kopflos", "--cost-center", "KS-2"])
kopflos = [r for r in store.keys(app.DB) if r["label"] == "kopflos"][0]
check("issue und context über die Kommandozeile",
      (rc1, rc2, kopflos["cost_center"], kopflos["application"], kopflos["labels"])
      == (0, 0, "KS-2", "n8n", '{"team": "ops"}'), (rc1, rc2, dict(kopflos)))

print("\n-- RFC-0064 Verbrauchssicht nennt Bytes")
_, body, _ = call("/v1/usage", key=KEY_KURS)
mine = json.loads(body)
check("Summen in Bytes", mine["bytes_up"] > 0 and mine["bytes_down"] > 0, mine)

print("\n-- RFC-0064 Migration: eine 0.2-Datenbank wird nachgezogen")
import sqlite3  # noqa: E402
ALT = os.path.join(tempfile.mkdtemp(prefix="aigw-alt-"), "gateway.db")
roh = sqlite3.connect(ALT)
roh.executescript("""
CREATE TABLE keys (id TEXT PRIMARY KEY, label TEXT NOT NULL UNIQUE, digest TEXT NOT NULL UNIQUE,
  created TEXT NOT NULL, revoked TEXT NOT NULL DEFAULT '', aliases TEXT NOT NULL DEFAULT '',
  ceiling TEXT NOT NULL DEFAULT 'yellow', personal_data INTEGER NOT NULL DEFAULT 0,
  budget_tokens INTEGER NOT NULL DEFAULT 0, rate_per_min INTEGER NOT NULL DEFAULT 0,
  owner TEXT NOT NULL DEFAULT '', cost_center TEXT NOT NULL DEFAULT '',
  project TEXT NOT NULL DEFAULT '', account TEXT NOT NULL DEFAULT 'default',
  tenant TEXT NOT NULL DEFAULT 'default');
CREATE TABLE usage (id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL,
  key_id TEXT NOT NULL, alias TEXT NOT NULL, supplier TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '', in_tokens INTEGER, out_tokens INTEGER,
  ms INTEGER NOT NULL DEFAULT 0, outcome TEXT NOT NULL DEFAULT 'ok');
INSERT INTO keys (id,label,digest,created,owner,cost_center,project)
  VALUES ('k1','laptop@joerg','d1','2026-08-24T10:00:00Z','Jörg','KS-ALT','privat');
INSERT INTO usage (time,key_id,alias,in_tokens,out_tokens) VALUES
  ('2026-09-01T10:00:00Z','k1','chat-default',100,20),
  ('2026-09-02T10:00:00Z','k1','chat-default',50,10);
""")
roh.commit()
roh.close()
db_alt = store.connect(ALT)
zeilen = list(db_alt.execute("SELECT * FROM usage ORDER BY id"))
check("alte Zeilen bekommen den Kontext ihres Schlüssels",
      all(z["ctx_cost_center"] == "KS-ALT" and z["ctx_project"] == "privat" for z in zeilen),
      [dict(z) for z in zeilen])
check("und sagen, dass er nachgetragen ist",
      all(z["ctx_source"] == "backfilled" for z in zeilen))
check("ihre Bytes bleiben unbekannt (NULL), nicht null",
      all(z["bytes_up"] is None and z["bytes_down"] is None for z in zeilen))
check("die Token-Zahlen sind unberührt", [z["in_tokens"] for z in zeilen] == [100, 50])
check("die Prüfspur hält die Nachtragung fest",
      [r["subject"] for r in store.audit(db_alt) if r["action"] == "usage.backfill"] == ["2 Zeilen"])
db_alt.close()
db_alt = store.connect(ALT)
check("ein zweiter Start trägt nichts noch einmal nach",
      len([r for r in store.audit(db_alt) if r["action"] == "usage.backfill"]) == 1)
db_alt.close()
shutil.rmtree(os.path.dirname(ALT), ignore_errors=True)

print("\n-- RFC-0064 Stufe 2: die Konfiguration wurde einmal übernommen")
check("die App pflegt selbst", (app.MODE, app.IMPORT_STATE) == ("app", "imported"),
      (app.MODE, app.IMPORT_STATE))
rows = {r["name"]: r for r in catalog.supplier_rows(app.DB)}
check("drei Quellen und drei Modellnamen in der Datenbank",
      sorted(rows) == ["eusrc", "fern", "lokal"] and len(catalog.alias_rows(app.DB)) == 3,
      (sorted(rows), len(catalog.alias_rows(app.DB))))
check("die Zugangsdaten liegen verschlüsselt, nicht im Klartext",
      rows["fern"]["credential"].startswith("v1:") and GEHEIM not in rows["fern"]["credential"],
      rows["fern"]["credential"][:12])
check("die Übernahme steht in der Prüfspur",
      any(r["action"] == "config.import" for r in store.audit(app.DB)))
_, body, _ = call("/", admin=True)
check("die Seite sagt, dass die Variablen nicht mehr gelesen werden",
      "Aus der Konfiguration übernommen" in body.decode("utf-8"))

print("\n-- RFC-0064 Stufe 2: Quelle und Modellname im Formular, wirksam ohne Neustart")
status, body, _ = call("/supplier", "POST", admin=True,
                       form=f"name=neu2&url={FAKE_URL}&light=green&credential={GEHEIM2}")
check("Quelle angelegt", "„neu2“ angelegt" in body.decode("utf-8"), body.decode("utf-8")[:0])
check("die Seite zeigt die neuen Zugangsdaten nicht", GEHEIM2 not in body.decode("utf-8"))
status, body, _ = call("/alias", "POST", admin=True,
                       form="name=eigener-name&targets=neu2%3Aklein-2")
check("Modellname angelegt", "„eigener-name“ angelegt" in body.decode("utf-8"))
key_neu, _ = store.issue(app.DB, "neu-nutzer", "test", aliases=["eigener-name"])
_, body, _ = call("/v1/models", key=key_neu)
check("der neue Name steht sofort in /v1/models",
      [m["id"] for m in json.loads(body)["data"]] == ["eigener-name"], body)
Fake.calls.clear()
status, body, _ = call("/v1/chat/completions", "POST", key=key_neu,
                       body={"model": "eigener-name", "messages": []})
check("und antwortet über die neue Quelle", status == 200 and
      Fake.calls[-1]["body"]["model"] == "klein-2", (status, Fake.calls[-1:]))
check("mit den im Formular gesetzten Zugangsdaten",
      Fake.calls[-1]["auth"] == "Bearer " + GEHEIM2, Fake.calls[-1]["auth"])

print("\n-- RFC-0064 Stufe 2: leeres Feld heißt unverändert, Entfernen ist ein Häkchen")
call("/supplier", "POST", admin=True, form=f"name=neu2&url={FAKE_URL}&light=green&credential=")
Fake.calls.clear()
call("/v1/chat/completions", "POST", key=key_neu, body={"model": "eigener-name", "messages": []})
check("ohne neue Eingabe bleiben die Zugangsdaten", Fake.calls[-1]["auth"] == "Bearer " + GEHEIM2,
      Fake.calls[-1]["auth"])
call("/supplier", "POST", admin=True,
     form=f"name=neu2&url={FAKE_URL}&light=green&drop_credential=1")
Fake.calls.clear()
call("/v1/chat/completions", "POST", key=key_neu, body={"model": "eigener-name", "messages": []})
check("mit Häkchen sind sie weg", Fake.calls[-1]["auth"] == "", Fake.calls[-1]["auth"])
call("/supplier", "POST", admin=True,
     form=f"name=neu2&url={FAKE_URL}&light=green&credential={GEHEIM2}")
eintraege = [dict(r) for r in store.audit(app.DB) if r["action"] == "supplier.set"]
check("die Prüfspur sagt, was geschah, nie den Wert",
      [e["detail"].split("zugangsdaten=")[1] for e in eintraege[:4]]
      == ["neu gesetzt", "entfernt", "unverändert", "neu gesetzt"]
      and not any(GEHEIM2 in e["detail"] for e in eintraege), eintraege[:4])

print("\n-- RFC-0064 Stufe 2: was abgelehnt wird")
status, body, _ = call("/supplier-delete", "POST", admin=True, form="name=neu2")
check("eine benutzte Quelle lässt sich nicht löschen, mit Namen des Nutzers",
      "eigener-name" in body.decode("utf-8") and "neu2" in {r["name"] for r in catalog.supplier_rows(app.DB)})
status, body, _ = call("/alias", "POST", admin=True, form="name=kaputt&targets=gibtsnicht%3Ax")
check("ein Modellname mit unbekannter Quelle wird nicht gespeichert",
      "nicht konfiguriert" in body.decode("utf-8")
      and "kaputt" not in {r["name"] for r in catalog.alias_rows(app.DB)})
status, body, _ = call("/supplier", "POST", admin=True, form="name=mit+leerzeichen&url=https%3A%2F%2Fx")
check("ein Name mit Leerzeichen wird abgelehnt", "höchstens 40 Zeichen" in body.decode("utf-8"))
status, body, _ = call("/supplier", "POST", admin=True, form="name=ftp&url=ftp%3A%2F%2Fx&light=green")
check("eine Adresse ohne http(s) wird abgelehnt", "http://" in body.decode("utf-8")
      and "ftp" not in {r["name"] for r in catalog.supplier_rows(app.DB)})
status, _, _ = call("/supplier", "POST", admin=False, form="name=heimlich&url=https%3A%2F%2Fx")
check("Quellen pflegen bleibt der Serververwaltung vorbehalten",
      status == 403 and "heimlich" not in {r["name"] for r in catalog.supplier_rows(app.DB)})

print("\n-- RFC-0064 Stufe 2: Löschen eines Modellnamens nennt die betroffenen Schlüssel")
status, body, _ = call("/alias-delete", "POST", admin=True, form="name=eigener-name")
check("die Seite nennt den beschränkten Schlüssel", "neu-nutzer" in body.decode("utf-8"))
status, body, _ = call("/v1/chat/completions", "POST", key=key_neu,
                       body={"model": "eigener-name", "messages": []})
check("und der Name ist sofort unbekannt", status == 400, status)
status, body, _ = call("/supplier-delete", "POST", admin=True, form="name=neu2")
check("jetzt ist die Quelle frei und gelöscht",
      "neu2" not in {r["name"] for r in catalog.supplier_rows(app.DB)}, body.decode("utf-8")[:0])

print("\n-- RFC-0064 Stufe 3: /report/v1 nur für die Rolle admin")
from datetime import datetime, timedelta, timezone  # noqa: E402
HEUTE = datetime.now(timezone.utc).date()
VON, BIS = (HEUTE - timedelta(days=1)).isoformat(), (HEUTE + timedelta(days=1)).isoformat()
Q = f"/report/v1/usage?from={VON}&to={BIS}"
status, body, _ = call(Q)
check("ohne Rolle: 403 als JSON", status == 403 and json.loads(body)["error"]["code"] == "forbidden",
      (status, body[:80]))
status, body, _ = call(Q, key=KEY_KURS)
check("ein Gateway-Schlüssel öffnet /report nicht", status == 403, status)
status, body, _ = call("/report/v1/keys", key=KEY_KURS)
check("auch die Schlüsselliste nicht", status == 403, status)

print("\n-- RFC-0064 Stufe 3: die Schnittstelle")
status, body, headers = call(Q + "&group_by=key", admin=True)
doc = json.loads(body)
check("200, JSON, mit complete_until", status == 200 and "complete_until" in doc
      and doc["complete"] is False, (status, doc.get("complete_until")))
per_key = {g["key"]: g for g in doc["groups"]}
summe = store.totals(app.DB)[kurs["id"]]
check("die Zahlen von kurs-app stimmen mit den Büchern überein",
      (per_key["kurs-app"]["calls"], per_key["kurs-app"]["bytes_up"], per_key["kurs-app"]["bytes_down"])
      == (summe["calls"], summe["bytes_up"], summe["bytes_down"]),
      (per_key.get("kurs-app"), dict(summe)))
status, body, _ = call(Q + "&group_by=cost_center&application=webtop", admin=True)
cc = {g["cost_center"]: g["calls"] for g in json.loads(body)["groups"]}
check("gruppiert nach der Kostenstelle zur Zeit der Anfrage, nicht der heutigen",
      set(cc) == {"KS-4711", "KS-9000"} and cc["KS-4711"] == 2, cc)
status, body, headers = call(Q + "&group_by=cost_center,day&format=csv", admin=True)
text = body.decode("utf-8")
check("CSV mit Kopfzeile", status == 200 and "text/csv" in headers.get("Content-Type", "")
      and text.startswith("cost_center,day,calls,"), (status, text[:60]))
check("und complete_until im Kopf, weil CSV keinen Platz dafür hat",
      headers.get("X-OAAP-Complete-Until", "").endswith("Z")
      and headers.get("X-OAAP-Complete") == "false", headers)
status, body, _ = call(Q + "&cost_centre=KS-4711", admin=True)
check("ein vertippter Filter: 400 statt allem", status == 400
      and "cost_centre" in json.loads(body)["error"]["message"], (status, body[:120]))
status, body, _ = call("/report/v1/usage?to=" + BIS, admin=True)
check("ohne from: 400", status == 400, status)
status, body, _ = call("/report/v1/keys", admin=True)
liste = json.loads(body)["keys"]
check("die Schlüsselliste nennt den heutigen Kontext",
      [k["cost_center"] for k in liste if k["key"] == "kurs-app"] == ["KS-9000"], liste[:1])
check("ohne Schlüsselwert und ohne Prüfsumme",
      store.KEY_PREFIX not in body.decode() and kurs["digest"] not in body.decode())

print("\n-- RFC-0064 Stufe 3: die Seite zeigt dieselben Zahlen wie die Schnittstelle")
status, body, _ = call("/auswertung", admin=True)
seite = body.decode("utf-8")
check("die Auswertung antwortet", status == 200 and "<svg" in seite, status)
_, body, _ = call(f"/report/v1/usage?from={(HEUTE - timedelta(days=29)).isoformat()}"
                  f"&to={BIS}", admin=True)
gesamt = json.loads(body)["totals"]["calls"]
aufrufe = seite.split('<div class="tile"><b>')[1].split("</b>")[0]
check("die Kachel „Aufrufe“ = totals.calls der Schnittstelle",
      aufrufe == f"{gesamt:,}".replace(",", "."), (aufrufe, gesamt))
check("die Seite nennt den Aufruf der Schnittstelle dazu", "/report/v1/usage?from=" in seite)
status, body, _ = call(f"/auswertung?von={VON}&bis={HEUTE}&nach=application&top=supplier"
                       f"&mass=bytes_down&application=webtop", admin=True)
seite = body.decode("utf-8")
check("mit Filter: nur webtop in der Legende", status == 200 and ">webtop</span>" in seite
      and ">n8n</span>" not in seite, status)
status, body, _ = call("/auswertung?von=gestern&nach=preis", admin=True)
check("Unsinn in der Auswahl wird ersetzt und benannt, kein Absturz",
      status == 200 and "gestern" in body.decode("utf-8") and "preis" in body.decode("utf-8"),
      status)
status, _, _ = call("/auswertung")
check("die Auswertung bleibt der Serververwaltung vorbehalten", status == 403, status)

print("\n-- §9.7 die härteste Regel: nirgends ein Prompt")
found = []
for root, _dirs, files in os.walk(TMP):
    for name in files:
        path = os.path.join(root, name)
        with open(path, "rb") as fh:
            blob = fh.read()
        if PROMPT.encode() in blob:
            found.append(path)
        if GEHEIM.encode() in blob or GEHEIM2.encode() in blob:
            found.append(path + " (Zugangsdaten!)")
check("keine Datei enthält den Prompt oder die Zugangsdaten", found == [], found)
check("und die Tabelle hat gar keine Spalte dafür — auch keine nachgezogene",
      not any(col in store.SCHEMA or any(col in c for _t, c, _d in store.ADDED_COLUMNS)
              for col in ("prompt", "content", "message", "response")))

print("\n-- §9.9 Prüfspur: Ausstellen und Widerrufen, keine Anfragen")
actions = [r["action"] for r in store.audit(app.DB)]
check("Ausstellen steht drin", "key.issue" in actions)
check("Widerrufen steht drin", "key.revoke" in actions)
check("einzelne Anfragen stehen nicht drin",
      not any(a.startswith("request") or a == "call" for a in actions), actions)

print("\n-- 0.5.5 Bezugsquellen aus Destinationen der Plattform (any: true)")
env = {"OAAP_DESTINATION_GAMINGPC_URL": "http://oaap-gateway-1:8098/destinations/gamingpc/",
       "OAAP_DESTINATION_INTERN_KI_URL": "http://oaap-gateway-1:8098/destinations/intern-ki",
       "OAAP_DESTINATION_X_URL": "ftp://nein", "OAAP_INSTANCE_NAMES": "https://x"}
dests = app.bound_destinations(env)
check("gebundene Destinationen werden gelesen, Name klein mit Bindestrich, Basis endet auf /",
      dests == [("gamingpc", "http://oaap-gateway-1:8098/destinations/gamingpc/"),
                ("intern-ki", "http://oaap-gateway-1:8098/destinations/intern-ki/")], dests)
check("eine Adresse unter der Destination wird ihr zugeordnet",
      app.destination_of("http://oaap-gateway-1:8098/destinations/gamingpc/v1", dests) == "gamingpc")
check("eine fremde Adresse nicht",
      app.destination_of("http://oaap-gateway-1:8098/destinations/gamingpcx/v1", dests) == "")
html_ = app.destinations_form([("gpc", "http://oaap-gateway-1:8098/destinations/gamingpc/v1",
                                "yellow", False, True)], dests)
check("eine schon genutzte Destination wird nicht noch einmal angeboten, die andere schon",
      'value="gamingpc"' not in html_ and 'value="intern-ki"' in html_
      and "destinations/intern-ki/v1" in html_, html_[:300])
check("vorgeschlagen ist gelb, und es gibt kein Feld für Zugangsdaten",
      'value="yellow" checked' in html_ and 'name="credential"' not in html_)
check("ohne Destination kein Abschnitt", app.destinations_form([], []) == "")
old_env = dict(os.environ)
os.environ.update(env)
try:
    card = app.suppliers_card()
finally:
    os.environ.clear()
    os.environ.update(old_env)
check("die Karte Bezugsquellen zeigt den Abschnitt, wenn die App bearbeitbar ist",
      ("Aus Destinationen der Plattform" in card) == (app.MODE == "app"), app.MODE)

print("\n-- 0.6 Reiter: Dashboard, Letzte Anfragen, Auswertung, Schlüssel, Modelle, Bezugsquellen")
REITER = ["Übersicht", "Letzte Anfragen", "Auswertung", "Schlüssel", "Kohorten", "Vorlagen",
          "Modelle", "Bezugsquellen"]
for pfad in ("/", "/anfragen", "/auswertung", "/schluessel", "/kohorten", "/modelle", "/quellen"):
    status, body, _ = call(pfad, admin=True)
    seite = body.decode("utf-8")
    nav = seite.split('<nav class="oaap-tabs"')[1].split("</nav>")[0] if '<nav class="oaap-tabs"' in seite else ""
    check(f"{pfad} antwortet mit allen Reitern in der Reihenfolge",
          status == 200 and [seite_ for seite_ in REITER if seite_ in nav] == REITER
          and all(nav.index(REITER[i]) < nav.index(REITER[i + 1]) for i in range(len(REITER) - 1)), status)
    check(f"{pfad}: genau ein Reiter ist markiert", nav.count('aria-current="page"') == 1)
    status, _, _ = call(pfad)
    check(f"{pfad} bleibt der Serververwaltung vorbehalten", status == 403, status)
status, _, _ = call("/gibtsnicht", admin=True)
check("eine unbekannte Seite ist 404, kein Dashboard", status == 404, status)

print("\n-- 0.6 Dashboard: Kacheln aus denselben Messzeilen")
from datetime import datetime as _dt, timedelta as _td, timezone as _tz  # noqa: E402
import dash  # noqa: E402
jetzt = _dt.now(_tz.utc)
erwartet = app.DB.execute("SELECT COUNT(*) AS n FROM usage WHERE time >= ?",
                          (dash.stamp(jetzt - _td(hours=24)),)).fetchone()["n"]
status, body, _ = call("/", admin=True)
seite = body.decode("utf-8")
kachel = seite.split("Anfragen · 24 h</span>")[1].split("<b>")[1].split("</b>")[0]
check("die Kachel „Anfragen · 24 h“ = Zeilen der letzten 24 Stunden",
      kachel == f"{erwartet:,}".replace(",", "."), (kachel, erwartet))
check("das Dashboard zeichnet den Stundenverlauf und vier Ranglisten",
      seite.count("<rect") >= 1 and "Top 10 Modellnamen" in seite and "Top 10 Schlüssel" in seite
      and "Top 10 Bezugsquellen" in seite and "Ausgänge" in seite)
check("es aktualisiert sich selbst", 'http-equiv="refresh"' in seite)
check("das Dashboard nennt die Übernahme aus der Konfiguration weiter",
      "Aus der Konfiguration übernommen" in seite)
status, body, _ = call("/?fenster=30d&mass=tokens&model=chat-default", admin=True)
seite = body.decode("utf-8")
check("Fenster, Maß und Filter werden übernommen",
      status == 200 and 'class="pill on" href="./?mass=tokens&amp;model=chat-default&amp;fenster=30d"' in seite
      and "gefiltert" in seite, seite[:0])
rows, _ = dash.top(app.DB, "", "model", "calls", {"model": "chat-default"})
check("die Rangliste mit Filter nennt nur den gefilterten Namen",
      [n for n, _ in rows] == ["chat-default"], rows)
status, body, _ = call("/?fenster=99y&mass=preis", admin=True)
check("Unsinn in der Auswahl fällt auf die Vorgabe zurück, kein Absturz",
      status == 200 and 'class="pill on" href="./?mass=calls&amp;fenster=4h"' in body.decode("utf-8"))
check("ms-Rangliste ohne Prozentanteil",
      "<small>" not in dash.bar_list([("a", 120)], False, str, share=False))
check("ago: gerade eben / vor Min / noch nie",
      dash.ago(dash.stamp(jetzt), jetzt) == "gerade eben"
      and dash.ago(dash.stamp(jetzt - _td(minutes=7)), jetzt) == "vor 7 Min"
      and dash.ago(None) == "noch nie")
stunden = dash.hourly(app.DB, 24, jetzt)
check("24 Stundenfächer, die Summe = Zeilen der letzten 24 h (bis auf die angebrochene erste Stunde)",
      len(stunden) == 24 and 0 < sum(h["calls"] for h in stunden) <= erwartet)

print("\n-- 0.6 Letzte Anfragen mit Filter")
status, body, _ = call("/anfragen?ausgang=fehler&anzahl=200", admin=True)
seite = body.decode("utf-8")
fehler = app.DB.execute("SELECT COUNT(*) AS n FROM usage WHERE outcome NOT LIKE 'ok%'").fetchone()["n"]
check("nur nicht beantwortete Zeilen", status == 200
      and seite.count("<tr><td class=\"muted nowrap\"") == min(fehler, 50)
      and "beantwortet, mit Token-Zahlen</span>" not in seite, (fehler,))
status, body, _ = call("/anfragen?model=nur-lokal", admin=True)
seite = body.decode("utf-8")
check("Filter nach Modellname", "<code>chat-default</code>" not in seite.split("Zeiten in")[1])
check("kein Prompt auf der Seite", PROMPT not in seite)

print("\n-- 0.6 Verbindungstest einer Bezugsquelle")
Fake.calls.clear()
status, body, _ = call("/supplier-test", "POST", admin=True, form="name=fern")
seite = body.decode("utf-8")
check("Test antwortet auf dem Reiter Bezugsquellen", status == 200
      and 'aria-current="page">Bezugsquellen' in seite, status)
check("erreichbar, mit Modellliste", "erreichbar — HTTP 200" in seite and "fern-modell" in seite,
      seite[seite.find("Verbindungstest"):][:300])
check("die Quelle wurde mit GET /v1/models und ihren Zugangsdaten gefragt",
      [c["path"] for c in Fake.calls] == ["/v1/models"] and Fake.calls[0]["auth"] == "Bearer " + GEHEIM,
      Fake.calls)
check("die Zugangsdaten stehen nicht auf der Seite", GEHEIM not in seite)
status, body, _ = call("/supplier-test", "POST", admin=True, form="name=*")
seite = body.decode("utf-8")
check("Alle testen fragt jede Quelle", all(f"<b>{n}</b>" in seite for n in ("eusrc", "fern", "lokal")))
app.SUPPLIERS["tot"] = {"name": "tot", "url": "http://127.0.0.1:9/v1", "light": "green",
                        "credential": ""}
status, body, _ = call("/supplier-test", "POST", admin=True, form="name=tot")
seite = body.decode("utf-8")
check("eine tote Quelle: nicht erreichbar, mit Art des Fehlers", "nicht erreichbar" in seite,
      seite[seite.find("Verbindungstest"):][:300])
del app.SUPPLIERS["tot"]
cls, text, advice = app.probe_verdict({"name": "intern", "status": 403, "ms": 50, "ids": [],
                                       "error": "", "via": "intern"})
check("403 heißt: Weg steht, Anmeldung falsch — mit Verweis auf Destination und Connector",
      cls == "serious" and "Anmeldung" in text and "Connector" in advice)
cls, text, advice = app.probe_verdict({"name": "intern", "status": 502, "ms": 50, "ids": [],
                                       "error": "", "via": "intern"})
check("502 über eine Destination: Tunnel und Angebot prüfen", cls == "critical" and "Tunnel" in advice)
cls, _, advice = app.probe_verdict({"name": "x", "status": 404, "ms": 5, "ids": [], "error": "",
                                    "via": ""})
check("404: Adresse bis /v1 prüfen", cls == "warning" and "/v1" in advice)
cls, text, advice = app.probe_verdict({"name": "intern", "status": 404, "ms": 30, "ids": [],
                                       "error": "The inner node does not offer 'mg' on this "
                                                "tunnel (oaap connect offers selftest).",
                                       "via": "intern"})
check("404 der Plattform „not offered“: Angebot fehlt, nicht die Adresse",
      cls == "critical" and "bietet das Ziel nicht an" in text and "Angebot" in advice)
cls, text, _ = app.probe_verdict({"name": "intern", "status": 502, "ms": 30, "ids": [],
                                  "error": "The tunnel 'oaapi01' is not connected -- the inner",
                                  "via": "intern"})
check("502 der Plattform „not connected“: Tunnel nicht verbunden",
      cls == "critical" and "Tunnel ist nicht verbunden" in text)
status, body, _ = call("/supplier-test", "POST", admin=False, form="name=fern")
check("der Test bleibt der Serververwaltung vorbehalten", status == 403, status)
check("im Reiter steht „Alle testen“, keine Knöpfe in den Zeilen",
      app.suppliers_card().count('action="supplier-test"') == 1)
check("je Quelle ein Testknopf auf ihrer Seite",
      all(app.supplier_page("t", "admin", n).count('action="supplier-test"') == 1 for n in app.SUPPLIERS))

print("\n-- 0.6 Test eines Modellnamens: eine Mini-Anfrage je Ziel")
Fake.calls.clear()
vorher = app.DB.execute("SELECT COUNT(*) AS n FROM usage").fetchone()["n"]
status, body, _ = call("/alias-test", "POST", admin=True, form="name=chat-default")
seite = body.decode("utf-8")
check("Test antwortet auf dem Reiter Modelle",
      status == 200 and 'aria-current="page">Modelle' in seite, status)
check("jedes Ziel antwortet", seite.count("antwortet — HTTP 200") == 2, seite[:0])
check("je Ziel eine Anfrage mit höchstens einem Token und dem Modell der Quelle",
      [c["body"]["model"] for c in Fake.calls] == ["fern-modell", "eu-modell"]
      and all(c["body"]["max_tokens"] == 1 for c in Fake.calls), Fake.calls)
check("der Test zählt nicht in den Verbrauch",
      app.DB.execute("SELECT COUNT(*) AS n FROM usage").fetchone()["n"] == vorher)
status, body, _ = call("/alias-test", "POST", admin=True, form="name=gibtsnicht")
check("ein unbekannter Name: Meldung statt Absturz", status == 200 and "gibt es nicht" in body.decode())

print("\n-- 0.6 Kohorten: Tabelle einfügen, Schlüssel je Zeile, mit Ablauf")
from urllib.parse import urlencode as _ue  # noqa: E402
import store as _store  # noqa: E402
morgen = (_dt.now(_tz.utc) + _td(days=3)).strftime("%Y-%m-%d")
tabelle = "Name\tE-Mail\nAnna Beispiel\ta@example.org\nBernd Muster\t\nCarla Probe\tc@example.org\n"
status, body, hdrs = call("/cohort-issue", "POST", admin=True, form=_ue([
    ("kohorte", "kurs-2026-11"), ("bis", morgen), ("erste", "01"), ("teilnehmer", tabelle),
    ("project", ""), ("cost_center", "KS-1"), ("alias", "nur-lokal"), ("ceiling", "yellow"),
    ("budget", "5000"), ("rate", "0")]))
seite = body.decode("utf-8")
import re as _re  # noqa: E402
werte = _re.findall(_re.escape(_store.KEY_PREFIX) + r"[A-Za-z0-9_-]+", seite)
check("drei Schlüssel auf der Antwortseite", status == 200 and len({w for w in werte}) == 3, (status, len(werte)))
check("die Tabelle kommt mit Kennung und Schlüssel zurück, Tab bleibt Tab",
      "Name\tE-Mail\t\tKennung\tSchlüssel" not in seite and "Name\tE-Mail\tKennung\tSchlüssel" in seite
      and "Anna Beispiel\ta@example.org\t01\tsk-oaap-" in seite, seite[seite.find("textarea"):][:300])
check("und als CSV zum Herunterladen", 'download="kurs-2026-11-schluessel.csv"' in seite
      and "data:text/csv;charset=utf-8;base64," in seite)
check("die Antwort wird nie zwischengespeichert", hdrs.get("Cache-Control") == "no-store", hdrs)
zeilen = {r["label"]: r for r in _store.cohort_keys(app.DB, "kurs-2026-11")}
check("Etiketten wie bei den Schulungsservern, Name als Verantwortlicher, Projekt = Kohorte",
      sorted(zeilen) == ["kurs-2026-11-tn-01", "kurs-2026-11-tn-02", "kurs-2026-11-tn-03"]
      and zeilen["kurs-2026-11-tn-02"]["owner"] == "Bernd Muster"
      and zeilen["kurs-2026-11-tn-01"]["project"] == "kurs-2026-11"
      and zeilen["kurs-2026-11-tn-01"]["cost_center"] == "KS-1", zeilen and list(zeilen))
r1 = zeilen["kurs-2026-11-tn-01"]
check("Ablauf am Ende des Tages, Modellname und Budget übernommen",
      r1["expires"] > _dt.now(_tz.utc).strftime("%Y-%m-%dT%H:%M:%SZ") and r1["aliases"] == "nur-lokal"
      and r1["budget_tokens"] == 5000, dict(r1))
anna = seite.split("Anna Beispiel\ta@example.org\t01\t")[1].split("\n")[0]
status, body, _ = call("/v1/models", key=anna)
check("Annas Schlüssel funktioniert", status == 200
      and [m["id"] for m in json.loads(body)["data"]] == ["nur-lokal"], body[:200])
check("die Schlüsselliste bleibt übersichtlich: Kohorten-Schlüssel nur im Reiter Kohorten",
      "kurs-2026-11-tn-01" not in call("/schluessel", admin=True)[1].decode()
      and "im Reiter <a href=\"kohorten\">Kohorten</a>" in call("/schluessel", admin=True)[1].decode())
kseite = call("/kohorten", admin=True)[1].decode()
check("der Reiter Kohorten zeigt die Kohorte mit drei gültigen Sitzen",
      "kurs-2026-11" in kseite and "3 von 3 gültig" in kseite and "Bernd Muster" in kseite)
check("kein Schlüsselwert auf dem Reiter danach", _store.KEY_PREFIX not in kseite)

print("\n-- 0.6 Ablauf: wie widerrufen, aber kein Fehlversuch")
app.DB.execute("UPDATE keys SET expires=? WHERE cohort='kurs-2026-11'", ("2020-01-01T00:00:00Z",))
app.DB.commit()
vorher_fehl = len(app._FAILS.get("127.0.0.1", []))
status, body, _ = call("/v1/models", key=anna)
check("abgelaufen: dieselbe 403 wie widerrufen", status == 403 and json.loads(body) == app.DENIED, status)
status, _, _ = call("/v1/chat/completions", "POST", key=anna,
                    body={"model": "nur-lokal", "messages": [{"role": "user", "content": "x"}]})
check("auch für Anfragen", status == 403, status)
check("und zählt nicht als Fehlversuch", len(app._FAILS.get("127.0.0.1", [])) == vorher_fehl)
check("Reiter zeigt „abgelaufen“", "abgelaufen" in call("/kohorten", admin=True)[1].decode())
status, body, _ = call("/cohort-extend", "POST", admin=True,
                       form=_ue([("kohorte", "kurs-2026-11"), ("bis", morgen)]))
check("verlängern: alle drei gelten wieder", "3 Schlüssel gelten" in body.decode("utf-8"), body[:0])
status, body, _ = call("/v1/models", key=anna)
check("Annas Schlüssel geht wieder", status == 200, status)
status, body, _ = call("/cohort-extend", "POST", admin=True,
                       form=_ue([("kohorte", "kurs-2026-11"), ("bis", "2020-01-01")]))
check("verlängern in die Vergangenheit wird abgelehnt", "Zukunft" in body.decode("utf-8"))

print("\n-- 0.6 Nachgenerieren: Kennung bleibt vergeben, abweichende oder nächste freie")
status, body, _ = call("/revoke", "POST", admin=True,
                       form="label=kurs-2026-11-tn-02&back=kohorten")
check("ein Sitz widerrufen, Antwort im Reiter Kohorten",
      'aria-current="page">Kohorten' in body.decode("utf-8"))
status, body, _ = call("/cohort-issue", "POST", admin=True, form=_ue([
    ("kohorte", "kurs-2026-11"), ("bis", morgen), ("teilnehmer", "Bernd Muster;02")]))
seite = body.decode("utf-8")
check("02 noch einmal: abgelehnt, mit Vorschlag 02b, kein Schlüssel",
      "02b" in seite and _store.KEY_PREFIX not in seite.split("<textarea")[1], seite[:0])
status, body, _ = call("/cohort-issue", "POST", admin=True, form=_ue([
    ("kohorte", "kurs-2026-11"), ("bis", morgen), ("teilnehmer", "Bernd Muster;02"), ("frei", "1")]))
seite = body.decode("utf-8")
check("mit „nächste freie“: 02b, und die Tabelle nennt die neue Kennung",
      "Bernd Muster;02;02b;sk-oaap-" in seite, seite[seite.find("<textarea"):][:200])
status, body, _ = call("/cohort-issue", "POST", admin=True, form=_ue([
    ("kohorte", "kurs-2026-11"), ("bis", morgen), ("teilnehmer", "Dora;02c")]))
check("abweichende Kennung direkt: 02c", "Dora;02c;sk-oaap-" in body.decode("utf-8"))
status, body, _ = call("/cohort-issue", "POST", admin=True, form=_ue([
    ("kohorte", "Kurs 1"), ("bis", morgen), ("teilnehmer", "X")]))
check("falscher Name der Kohorte: Meldung, die Eingabe bleibt stehen",
      "Name der Kohorte" in body.decode("utf-8") and ">X</textarea>" in body.decode("utf-8"))
status, body, _ = call("/cohort-issue", "POST", admin=True, form=_ue([
    ("kohorte", "kurs-x"), ("bis", ""), ("teilnehmer", "X")]))
check("ohne Ende keine Kohorte", "braucht ein Ende" in body.decode("utf-8"))

print("\n-- 0.15 Kohorte als Bereich TN00 … TN03, ZIP zum Verteilen")
status, body, _ = call("/cohort-issue", "POST", admin=True, form=_ue([
    ("kohorte", "kurs-tn"), ("bis", morgen), ("praefix", "TN"), ("von", "0"), ("bis_nr", "3"),
    ("teilnehmer", ""), ("alias", "nur-lokal"), ("ceiling", "yellow")]))
seite = body.decode("utf-8")
zeilen = {r["label"]: r for r in _store.cohort_keys(app.DB, "kurs-tn")}
check("vier Schlüssel, Etiketten kurs-tn-tn-00 … 03, Teilnehmer-ID als Verantwortlicher",
      sorted(zeilen) == [f"kurs-tn-tn-0{i}" for i in range(4)]
      and zeilen["kurs-tn-tn-02"]["owner"] == "TN02", list(zeilen))
m = _re.search(r'download="kurs-tn-schluessel.zip" href="data:application/zip;base64,([A-Za-z0-9+/=]+)"', seite)
check("ZIP-Knopf auf der Antwortseite", m is not None, seite[:0])
import base64 as _b64, io as _io, zipfile as _zf  # noqa: E401,E402
z = _zf.ZipFile(_io.BytesIO(_b64.b64decode(m.group(1)))) if m else None
liste = sorted(z.namelist()) if z else []
check("ZIP: LIESMICH, Übersicht, vier Teilnehmer-Dateien, Vorlage für VS Code",
      liste == ["LIESMICH.txt", "kurs-tn-uebersicht.csv", "teilnehmer/TN00.txt", "teilnehmer/TN01.txt",
                "teilnehmer/TN02.txt", "teilnehmer/TN03.txt", "vorlagen/chatLanguageModels.json"], liste)
tn02 = z.read("teilnehmer/TN02.txt").decode("utf-8") if z else ""
schluessel = _re.search(r"API-Schlüssel: (\S+)", tn02)
check("TN02.txt nennt Adresse dieses Gateways und Modell", "/v1" in tn02 and "nur-lokal" in tn02, tn02)
check("der Schlüssel aus TN02.txt funktioniert", schluessel is not None
      and call("/v1/models", key=schluessel.group(1))[0] == 200)
uebersicht = z.read("kurs-tn-uebersicht.csv").decode("utf-8") if z else ""
check("die Übersicht nennt alle vier mit Schlüssel", all(f"TN0{i};0{i};sk-oaap-" in uebersicht for i in range(4)),
      uebersicht[:0])
vorlage = z.read("vorlagen/chatLanguageModels.json").decode("utf-8") if z else ""
check("die Vorlage im ZIP trägt keinen Schlüssel", "sk-oaap-" not in vorlage and "nur-lokal" in vorlage)
status, body, _ = call("/cohort-issue", "POST", admin=True, form=_ue([
    ("kohorte", "kurs-tn"), ("bis", morgen), ("von", "4"), ("bis_nr", "5"), ("teilnehmer", "Anna")]))
check("Liste und Bereich zugleich: abgelehnt, nichts ausgestellt", "nicht beides" in body.decode("utf-8")
      and len(_store.cohort_keys(app.DB, "kurs-tn")) == 4)
status, body, _ = call("/cohort-issue", "POST", admin=True, form=_ue([
    ("kohorte", "kurs-tn"), ("bis", morgen), ("praefix", "T N"), ("von", "4"), ("bis_nr", "5")]))
check("falsches Präfix: Meldung, Eingabe bleibt", "Präfix" in body.decode("utf-8")
      and 'value="T N"' in body.decode("utf-8"))
status, body, _ = call("/cohort-issue", "POST", admin=True, form=_ue([
    ("kohorte", "kurs-tn"), ("bis", morgen), ("praefix", "TN"), ("von", "3"), ("bis_nr", "4")]))
seite = body.decode("utf-8")
check("ergänzen um 03–04: 03 vergeben (mit Grund), 04 neu",
      "TN03;03;(nicht ausgestellt" in seite and "TN04;04;sk-oaap-" in seite, seite[seite.find("<textarea"):][:300])

print("\n-- 0.6 Kohorte widerrufen: nur mit „wirklich“")
status, body, _ = call("/cohort-revoke", "POST", admin=True, form="kohorte=kurs-2026-11")
check("ohne Häkchen nichts", "wirklich" in body.decode("utf-8")
      and call("/v1/models", key=anna)[0] == 200)
status, body, _ = call("/cohort-revoke", "POST", admin=True, form="kohorte=kurs-2026-11&confirm=1")
check("mit Häkchen alle gültigen widerrufen", "4 Schlüssel widerrufen" in body.decode("utf-8"),
      body.decode("utf-8")[:0])
check("Annas Schlüssel ist tot", call("/v1/models", key=anna)[0] == 403)
check("Prüfspur: Kohorte verlängert und widerrufen",
      {"cohort.extend", "cohort.revoke"} <= {r["action"] for r in _store.audit(app.DB)})

print("\n-- 0.6 einzelner Schlüssel mit Ablauf")
status, body, _ = call("/issue", "POST", admin=True, form=f"label=gast&bis={morgen}")
check("ausgestellt, im Reiter Schlüssel mit „bis“",
      _store.KEY_PREFIX in body.decode() and "gast" in call("/schluessel", admin=True)[1].decode()
      and _store.keys(app.DB) and [r for r in _store.keys(app.DB) if r["label"] == "gast"][0]["expires"])

print("\n-- 0.6 Modellnamen aus einer Bezugsquelle")
status, body, _ = call("/modelle?quelle=lokal", admin=True)
seite = body.decode("utf-8")
check("die Modelle der Quelle stehen zum Anhaken da",
      status == 200 and seite.count('name="pick"') == 3 and "klein" in seite, status)
check("schon benutzte Modelle sind markiert", "schon als nur-lokal" in seite)
status, body, _ = call("/modelle?quelle=lokal&suche=fern", admin=True)
check("die Suche grenzt ein", body.decode().count('name="pick"') == 1)
check("Namensvorschlag ohne Hersteller und ohne Doppelpunkt",
      app.suggest_alias_name("meta-llama/Llama-3.3-70B:free") == "llama-3.3-70b-free"
      and app.suggest_alias_name("llama3.1:8b") == "llama3.1-8b")
status, body, _ = call("/alias-import", "POST", admin=True, form=_ue([
    ("quelle", "lokal"), ("pick", "0"), ("id_0", "eu-modell"), ("name_0", "eu-modell"),
    ("id_1", "fern-modell"), ("name_1", "fern-x"), ("pick", "2"), ("id_2", "klein"),
    ("name_2", "nur-lokal")]))
seite = body.decode("utf-8")
check("angehakt: einer angelegt, ein vorhandener Name nicht überschrieben",
      "1 Modellname(n) angelegt: eu-modell" in seite and "Schon vorhanden" in seite
      and "nur-lokal" in seite, seite[seite.find("angelegt") - 40:][:200])
check("der neue Name zeigt auf die Quelle, sofort ohne Neustart",
      app.ALIASES["eu-modell"]["targets"][0]["model"] == "eu-modell"
      and app.ALIASES["eu-modell"]["targets"][0]["supplier"] == "lokal"
      and "fern-x" not in app.ALIASES)
status, body, _ = call("/alias-import", "POST", admin=True, form=_ue([
    ("quelle", "lokal"), ("all", "1"), ("id_0", "eu-modell"), ("name_0", "eu-modell"),
    ("id_1", "fern-modell"), ("name_1", "fern-x")]))
check("„alle gezeigten anlegen“ ohne Häkchen", "fern-x" in app.ALIASES, body.decode()[:0])
status, body, _ = call("/alias-import", "POST", admin=True, form="quelle=gibtsnicht&pick=0&id_0=x")
check("unbekannte Quelle: Meldung", "gibt es nicht" in body.decode("utf-8"))

print("\n-- 0.6.1 temperature/top_p nicht weitergeben (Anthropic lehnt sie ab)")
import relay as _relay  # noqa: E402
status, body, _ = call("/supplier", "POST", admin=True,
                       form=f"name=ohnesampling&url={FAKE_URL}&light=green&drop_sampling=1")
check("Quelle mit der Einstellung angelegt", "angelegt" in body.decode("utf-8")
      and app.SUPPLIERS["ohnesampling"]["drop_sampling"] is True)
check("die Liste zeigt es", "ohne temperature/top_p" in app.suppliers_card())
call("/alias", "POST", admin=True, form="name=ohne-s&targets=ohnesampling%3Aklein")
key_s, _ = store.issue(app.DB, "sampling-test", "test", aliases=["ohne-s", "nur-lokal"])
Fake.calls.clear()
status, _, _ = call("/v1/chat/completions", "POST", key=key_s, body={
    "model": "ohne-s", "temperature": 0.7, "top_p": 0.9, "top_k": 5, "max_tokens": 9,
    "messages": [{"role": "user", "content": "x"}]})
gesendet = Fake.calls[-1]["body"] if Fake.calls else {}
check("temperature, top_p, top_k fehlen bei der Quelle, der Rest ist da",
      status == 200 and not ({"temperature", "top_p", "top_k"} & set(gesendet))
      and gesendet.get("max_tokens") == 9 and gesendet.get("messages"), gesendet)
Fake.calls.clear()
call("/v1/chat/completions", "POST", key=key_s, body={
    "model": "nur-lokal", "temperature": 0.7, "messages": [{"role": "user", "content": "x"}]})
check("eine andere Quelle bekommt temperature weiter",
      Fake.calls and Fake.calls[-1]["body"].get("temperature") == 0.7, Fake.calls[-1:])
Fake.calls.clear()
call("/v1/chat/completions", "POST", key=key_s, body={
    "model": "ohne-s", "stream": True, "temperature": 0.2,
    "messages": [{"role": "user", "content": "x"}]})
check("auch im Strom", Fake.calls and "temperature" not in Fake.calls[-1]["body"], Fake.calls[-1:])
check("Anthropic erkannt: immer ohne, egal was gespeichert ist",
      _relay.is_anthropic("https://api.anthropic.com/v1")
      and not _relay.is_anthropic("https://openrouter.ai/api/v1")
      and "temperature" not in _relay.outgoing({"url": "https://api.anthropic.com/v1"},
                                               {"temperature": 1, "model": "m"}))
gesehen = {}


class _Antwort:
    status = 200

    def read(self, *a):
        return json.dumps({"data": [{"id": "claude-sonnet-5-5"}]}).encode()

    def close(self):
        pass


def _urlopen(req, timeout=None):
    gesehen["url"], gesehen["h"] = req.full_url, {k.lower(): v for k, v in req.header_items()}
    return _Antwort()


_orig = _relay.urllib.request.urlopen
_relay.urllib.request.urlopen = _urlopen
try:
    st, ms, ids, err = _relay.probe({"url": "https://api.anthropic.com/v1", "credential": "k"})
finally:
    _relay.urllib.request.urlopen = _orig
check("Test bei Anthropic: mit anthropic-version, ohne Blättern, Modelle gelesen",
      gesehen["h"].get("anthropic-version") == "2023-06-01"
      and gesehen["url"].endswith("/v1/models?limit=1000")
      and ids == ["claude-sonnet-5-5"] and gesehen["h"].get("authorization") == "Bearer k", gesehen)
call("/supplier", "POST", admin=True, form=f"name=ohnesampling&url={FAKE_URL}&light=green")
check("abschalten geht (kein Häkchen)", app.SUPPLIERS["ohnesampling"]["drop_sampling"] is False)

print("\n-- 0.8.1 L14: Modellnamen, die ein Schlüssel nie erreicht; L15: Anthropic-Häkchen")
call("/supplier", "POST", admin=True, form=f"name=rotquelle&url={FAKE_URL}&light=red")
call("/alias", "POST", admin=True, form="name=nur-rot&targets=rotquelle%3Aklein")
status, body, _ = call("/issue", "POST", admin=True, form="label=gruen-key&aliases=nur-rot&ceiling=green")
text = body.decode("utf-8")
check("L14: ausgestellt, aber mit Warnung: nie erreichbar, Grund in deutschen Farben",
      "gruen-key" in text and "erreicht diese Modellnamen nie: nur-rot (rot liegt über der Obergrenze grün)" in text,
      text[text.find("Achtung"):][:300])
status, body, _ = call("/schluessel", "GET", admin=True)
check("L14: die Schlüsselliste markiert ihn", "nie erreichbar: nur-rot" in body.decode("utf-8"))
status, body, _ = call("/issue", "POST", admin=True, form="label=rot-key&aliases=nur-rot&ceiling=red")
check("L14: KÖDER: mit Obergrenze rot keine Warnung", "erreicht diese Modellnamen nie" not in body.decode("utf-8"))
status, body, _ = call("/issue", "POST", admin=True, form="label=gelb-key&aliases=ohne-s&ceiling=yellow")
status, body, _ = call("/key-aliases", "POST", admin=True, form="label=gelb-key&alias=nur-rot")
check("L14: auch beim Ändern der Modellnamen", "erreicht diese Modellnamen nie: nur-rot" in body.decode("utf-8"))
call("/supplier", "POST", admin=True, form="name=anthro&url=https%3A%2F%2Fapi.anthropic.com%2Fv1&light=yellow")
row = app.DB.execute("SELECT drop_sampling FROM suppliers WHERE name='anthro'").fetchone()
check("L15: Anthropic ohne mitgeschicktes (gesperrtes) Häkchen: gespeichert bleibt an", row[0] == 1, row[0])
app.DB.execute("UPDATE suppliers SET drop_sampling=0 WHERE name='anthro'")
call("/supplier", "POST", admin=True, form="name=anthro&url=https%3A%2F%2Fapi.anthropic.com%2Fv1&light=yellow")
row = app.DB.execute("SELECT drop_sampling FROM suppliers WHERE name='anthro'").fetchone()
check("L15: ein schon gekippter Wert wird beim nächsten Speichern wieder an", row[0] == 1, row[0])

print("\n-- 0.9.0 RFC-0101: X-OAAP-Light, die Ampel des Gesprächs als Decke je Anfrage")


def lit(path, key, light, body=None):
    headers = {"Authorization": "Bearer " + key, "X-OAAP-Light": light}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    req = urllib.request.Request(BASE + path, data=data, headers=headers,
                                 method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


key_licht, _ = store.issue(app.DB, "licht-gelb", "test", ceiling="yellow")
Fake.calls.clear()
status, body = lit("/v1/chat/completions", key_licht, "green",
                   {"model": "chat-default", "messages": []})
text = body.decode("utf-8")
check("grünes Gespräch, gelber Weg: 503, obwohl der Schlüssel bis gelb darf", status == 503, status)
check("der Code sagt: die Ampel des Gesprächs sperrt", '"conversation_light"' in text, text[:200])
check("der Satz nennt beide Farben", "steht auf grün" in text and "über gelb" in text, text[:300])
check("die Quelle wurde nicht angefasst", Fake.calls == [], Fake.calls)
status, _ = lit("/v1/chat/completions", key_licht, "green", {"model": "nur-lokal", "messages": []})
check("grünes Gespräch, grüner Weg: geht", status == 200, status)
rows = store.recent(app.DB, limit=1)
check("die Messzeile trägt die verlangte Ampel", rows[0]["light"] == "green", dict(rows[0]))
status, _ = lit("/v1/chat/completions", key_licht, "yellow", {"model": "chat-default", "messages": []})
check("gelbes Gespräch auf gelbem Schlüssel: geht", status == 200, status)
Fake.calls.clear()
status, body = lit("/v1/chat/completions", key_licht, "red", {"model": "nur-fern", "messages": []})
check("KÖDER: rot in der Kopfzeile lockert die Decke des Schlüssels nicht (503)", status == 503, status)
check("... und es ist die Sperre des Schlüssels, nicht die des Gesprächs",
      '"light_not_permitted"' in body.decode("utf-8") and Fake.calls == [], body[:200])
status, body = lit("/v1/chat/completions", key_licht, "blau", {"model": "nur-lokal", "messages": []})
check("ein unbekannter Wert wird abgelehnt, nicht übergangen (400)",
      status == 400 and '"bad_light"' in body.decode("utf-8"), (status, body[:200]))
status, body = lit("/v1/models", key_licht, "green")
farben = {m["id"]: m["oaap_light"] for m in json.loads(body)["data"]}
check("/v1/models im grünen Gespräch: nur grüne Namen",
      status == 200 and farben and set(farben.values()) == {"green"} and "chat-default" not in farben,
      farben)
status, body = lit("/v1/models", key_licht, "red")
check("/v1/models mit rot: wie ohne Kopfzeile (Decke des Schlüssels)",
      json.loads(body)["data"] == json.loads(call("/v1/models", key=key_licht)[1])["data"])
status, _, _ = call("/v1/chat/completions", "POST", key=key_licht,
                    body={"model": "nur-lokal", "messages": []})
check("ohne Kopfzeile bleibt die Messzeile leer", store.recent(app.DB, limit=1)[0]["light"] == "")

print("\n-- RFC-0118: der Rahmen der Plattform")
status, body, _ = call("/", admin=True)
seite = body.decode("utf-8")
check("Kit der Plattform geladen", "/platform/theme.css" in seite)
check("Rahmenskript der Plattform geladen", "/platform/app.js" in seite)
check("App-Name ohne OAAP", '<span class="oaap-appname">KI-Gateway</span>' in seite and "OAAP KI-Gateway" not in seite)
check("keine Rollen und kein Benutzer roh auf der Seite", "admin,user" not in seite)
check("keine eigene Palette", "#1e3a8a" not in seite and "--oaap-blue-900:" not in seite and "#172554" not in seite)
check("Fußzeile mit Name und Version", f"KI-Gateway {app.VERSION}" in seite)
check("erster Reiter heißt Übersicht", 'aria-current="page">Übersicht' in seite)

print("\n-- RFC-0118 §7: Listenbericht der Schlüssel")
for i in range(55):
    store.issue(app.DB, f"liste-{i:02d}", "test", project="Liste")
status, body, _ = call("/schluessel", admin=True)
seite = body.decode("utf-8")
check("Suche, Zählzeile, Blättern ab 50", 'name="q"' in seite and "oaap-countline" in seite
      and "Weitere 50" in seite, seite[:0])
check("keine Formulare in den Zeilen", 'action="revoke"' not in seite and 'action="context"' not in seite)
status, body, _ = call("/schluessel?q=liste-0", admin=True)
seite = body.decode("utf-8")
check("Suche filtert", "10 Schlüssel" in seite and "liste-10" not in seite, seite[seite.find("oaap-countline"):][:120])
status, body, _ = call("/schluessel?q=liste&sort=-label", admin=True)
seite = body.decode("utf-8")
check("Sortieren absteigend", seite.find("liste-54") < seite.find("liste-53") and 'aria-sort="descending"' in seite)
status, body, _ = call("/schluessel?q=liste&offset=50", admin=True)
check("zweite Seite", "51–55 von 55" in body.decode("utf-8"))
status, body, _ = call("/schluessel?zustand=widerrufen", admin=True)
seite = body.decode("utf-8")
check("Filter Zustand: nur widerrufene", "gleich-weg" in seite and "liste-01" not in seite)
status, body, _ = call("/schluessel?etikett=liste-01", admin=True)
seite = body.decode("utf-8")
check("Objektseite: zurück, Kontext, Widerrufen", status == 200 and "Zurück zu den Schlüsseln" in seite
      and 'action="context"' in seite and 'action="revoke"' in seite)
status, body, _ = call("/schluessel?etikett=gibtsnicht", admin=True)
check("unbekannter Schlüssel: Hinweis", status == 200 and "gibt es nicht" in body.decode("utf-8"))
status, body, _ = call("/context", "POST", admin=True, form="label=liste-01&project=Neu")
check("Kontext ändern führt zurück auf die Seite des Schlüssels",
      "geändert" in body.decode("utf-8") and "<h1>liste-01</h1>" in body.decode("utf-8"))
for i in range(55):
    store.revoke(app.DB, f"liste-{i:02d}", "test")

print("\n-- RFC-0118 §7: Letzte Anfragen blättern und sortieren")
n = app.DB.execute("SELECT COUNT(*) AS n FROM usage").fetchone()["n"]
status, body, _ = call("/anfragen", admin=True)
seite = body.decode("utf-8")
check("Zählzeile nennt alle Anfragen", (f"von {n} Anfragen" in seite) if n > 50 else (f"{n} Anfragen" in seite), n)
status, body, _ = call("/anfragen?sort=ms", admin=True)
check("sortierbar nach Dauer", status == 200 and 'aria-sort="ascending"' in body.decode("utf-8"))
status, body, _ = call("/anfragen?q=nur-lokal", admin=True)
seite = body.decode("utf-8").split("Zeiten in")[1]
check("Suche filtert in der Datenbank", "<code>chat-default</code>" not in seite)

print("\n-- RFC-0118 §7.5: Objektseiten für Modellname, Bezugsquelle, Kohorte")
status, body, _ = call("/modelle", admin=True)
seite = body.decode("utf-8")
check("Modellnamen: keine Knöpfe in den Zeilen", 'action="alias-test"' not in seite
      and 'href="modelle?name=chat-default"' in seite)
status, body, _ = call("/modelle?name=chat-default", admin=True)
seite = body.decode("utf-8")
check("Seite des Modellnamens: testen und zurück", 'action="alias-test"' in seite
      and "Zurück zu den Modellnamen" in seite)
status, body, _ = call("/quellen", admin=True)
check("Bezugsquellen: Zeile öffnet die Quelle", 'href="quellen?name=' in body.decode("utf-8"))
status, body, _ = call("/kohorten", admin=True)
seite = body.decode("utf-8")
check("Kohorten als Liste ohne Formulare in Zeilen", 'action="cohort-extend"' not in seite)
kohorten = store.cohorts(app.DB)
if kohorten:
    status, body, _ = call("/kohorten?kohorte=" + kohorten[0]["cohort"], admin=True)
    check("Seite der Kohorte: verlängern", 'action="cohort-extend"' in body.decode("utf-8"))


def mcp(method, params=None, admin=True):
    data = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode()
    headers = {"Content-Type": "application/json"}
    if admin:
        headers.update({"X-OAAP-User": "joerg", "X-OAAP-Roles": "admin,user"})
    else:
        headers.update({"X-OAAP-User": "anna", "X-OAAP-Roles": "user"})
    req = urllib.request.Request(BASE + "/mcp", data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def mtext(r):
    return r["result"]["content"][0]["text"]


print("\n-- RFC-0118 §9: MCP-Tür, nur lesen")
r = mcp("initialize", {"protocolVersion": "2025-06-18"})
check("initialize", r["result"]["serverInfo"]["name"] == "oaap-ai-gateway")
tools = mcp("tools/list")["result"]["tools"]
check("drei Lesewerkzeuge", {t["name"] for t in tools} == {"ai_gateway_usage", "ai_gateway_models",
                                                            "ai_gateway_suppliers"}, [t["name"] for t in tools])
check("alle nur lesend", all(t["annotations"]["readOnlyHint"] for t in tools))
r = mcp("tools/call", {"name": "ai_gateway_usage", "arguments": {"window": "30d"}})
doc = json.loads(mtext(r))
check("usage: Summen und Ranglisten", not r["result"]["isError"] and doc["calls"] > 0
      and doc["by_model"]["top"], doc)
r = mcp("tools/call", {"name": "ai_gateway_usage", "arguments": {"window": "1y"}})
check("usage: unbekanntes Fenster als Ablehnung", r["result"]["isError"])
r = mcp("tools/call", {"name": "ai_gateway_models", "arguments": {}})
doc = json.loads(mtext(r))
check("models: die Modellnamen mit Ampel", doc["count"] == len(app.ALIASES)
      and all(m["light"] for m in doc["models"]), doc)
r = mcp("tools/call", {"name": "ai_gateway_suppliers", "arguments": {}})
raw = mtext(r)
check("suppliers: ohne Adressen und Zugangsdaten", "http" not in raw and GEHEIM not in raw
      and json.loads(raw)["count"] == len(app.SUPPLIERS), raw[:200])
alles = "".join(mtext(mcp("tools/call", {"name": n, "arguments": {}})) for n in
                ("ai_gateway_usage", "ai_gateway_models", "ai_gateway_suppliers"))
check("nie ein Schlüsselwert", store.KEY_PREFIX not in alles and GEHEIM not in alles)
for n in ("ai_gateway_usage", "ai_gateway_models", "ai_gateway_suppliers"):
    r = mcp("tools/call", {"name": n, "arguments": {}}, admin=False)
    check(f"{n}: ohne admin abgelehnt wie die Seite", r["result"]["isError"]
          and "Serververwaltung" in mtext(r))
check("Vorlagen für die Hauptaufgaben", len(mcp("prompts/list")["result"]["prompts"]) == 2)
check("GET /mcp: 405", call("/mcp", admin=True)[0] == 405)

print("\n-- 0.18 Ollama-Tür: Schlüssel im Pfad, höchstens 24 Stunden")
app._FAILS.clear()
from datetime import datetime as _dt, timedelta as _td, timezone as _tz
_in = lambda h: (_dt.now(_tz.utc) + _td(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
k_tag, _ = store.issue(app.DB, "olla-tag", "test", aliases=["chat-default", "nur-lokal"],
                       ceiling="yellow", expires=_in(10), cohort="olla")
k_lang, _ = store.issue(app.DB, "olla-lang", "test", aliases=["chat-default"], ceiling="yellow",
                        expires=_in(72))
k_ewig, _ = store.issue(app.DB, "olla-ewig", "test", aliases=["chat-default"], ceiling="yellow")
O = f"/ollama/{k_tag}"
status, body, _ = call(O + "/")
check("GET / → Ollama is running", status == 200 and body == b"Ollama is running", body)
status, body, _ = call(O + "/api/version")
check("/api/version", status == 200 and json.loads(body)["version"] >= "0.6.4", body)
status, body, _ = call(O + "/api/tags")
names = [m["name"] for m in json.loads(body)["models"]] if status == 200 else []
check("/api/tags: nur die Modellnamen des Schlüssels, mit :latest",
      "chat-default:latest" in names and "nur-fern:latest" not in names, names)
status, body, _ = call(O + "/api/show", "POST", body={"model": "chat-default:latest"})
check("/api/show mit Werkzeugen", status == 200 and "tools" in json.loads(body)["capabilities"], body[:120])
status, body, _ = call(O + "/api/show", "POST", body={"model": "nur-fern:latest"})
check("/api/show für fremdes Modell: 404 wie Ollama", status == 404 and b"not found" in body, body)
Fake.calls.clear()
status, body, _ = call(O + "/v1/chat/completions", "POST",
                       body={"model": "chat-default:latest", "stream": False,
                             "messages": [{"role": "user", "content": PROMPT}],
                             "tools": [{"type": "function", "function": {"name": "t", "parameters": {}}}]})
check("Chat über die Tür: 200", status == 200 and b"Hallo" in body, body[:120])
check("an die Quelle ohne :latest, Werkzeuge durchgereicht",
      Fake.calls and Fake.calls[-1]["body"]["model"] == "eu-modell"
      and Fake.calls[-1]["body"].get("tools"), Fake.calls[-1:])
status, body, headers = call(O + "/v1/chat/completions", "POST",
                             body={"model": "chat-default:latest", "stream": True, "messages": []})
check("Chat mit Strom", status == 200 and b"[DONE]" in body, body[-60:])
rows = [r for r in store.recent(app.DB, [x for x in store.keys(app.DB) if x["label"] == "olla-tag"][0]["id"], 5)]
check("Messzeilen wie über /v1", len(rows) >= 2 and rows[0]["alias"] == "chat-default", [dict(r) for r in rows[:1]])
status, body, _ = call(O + "/v1/chat/completions", "POST", key="sk-oaap-anderer",
                       body={"model": "chat-default", "messages": []})
check("eine Authorization-Kopfzeile ändert nichts: der Pfad zählt", status == 200, status)
status, body, _ = call(f"/ollama/{k_lang}/api/tags")
check("Schlüssel mit 3 Tagen: 403 mit Grund", status == 403
      and json.loads(body)["error"]["code"] == "ollama_not_allowed", body)
status, body, _ = call(f"/ollama/{k_ewig}/api/version")
check("Schlüssel ohne Ende: 403", status == 403 and "kein Ende" in body.decode(), body)
app._FAILS.clear()
status, body, _ = call("/ollama/sk-oaap-erfunden/api/tags")
check("erfundener Schlüssel: 403 wie an /v1", status == 403 and body == call("/v1/models")[1], body)
app._FAILS.clear()
store.revoke(app.DB, "olla-tag", "test")
check("widerrufen: 403", call(O + "/api/tags")[0] == 403)
k_neu, _ = store.issue(app.DB, "olla-neu", "test", ceiling="yellow", expires=_in(5))
status, body, _ = call(f"/ollama/{k_neu}/api/chat", "POST", body={})
check("/api/chat kennt die Tür nicht: 404 mit Hinweis", status == 404
      and b"/v1/chat/completions" in body, body)
check("das App-Log schwärzt den Schlüssel",
      app.OLLAMA_SEGMENT.sub(r"\1***", f'"GET {O}/api/tags HTTP/1.1" 200 -') ==
      '"GET /ollama/***/api/tags HTTP/1.1" 200 -')
app._FAILS.clear()

print("\n-- 0.17 Messzugang Ollama-Attrappe")
app._FAILS.clear()   # Fehlversuche früherer Abschnitte kommen von derselben Adresse
status, _, _ = call("/ollama/irgendwas/api/tags")
check("aus: 404", status == 404, status)
status, body, _ = call("/messzugang", admin=True)
check("Seite zeigt „aus“", status == 200 and "Messung starten" in body.decode(), status)
check("ohne admin keine Seite", call("/messzugang")[0] == 403)
check("ohne admin kein Start", call("/messzugang", "POST", form="aktion=starten&stunden=2")[0] == 403
      and not app.PROBE.active())
status, body, _ = call("/messzugang", "POST", admin=True, form="aktion=starten&stunden=2")
check("Start durch admin", status == 200 and app.PROBE.active() and app.PROBE.secret in body.decode())
geh = app.PROBE.secret
status, body, headers = call(f"/ollama/{geh}/")
check("GET / am Geheimnis: Ollama is running", status == 200 and body == b"Ollama is running", body)
status, body, _ = call(f"/ollama/{geh}/api/tags")
check("/api/tags", status == 200 and json.loads(body)["models"], body[:80])
status, body, headers = call(f"/ollama/{geh}/api/chat", "POST",
                             body={"model": "oaap-messung:latest",
                                   "messages": [{"role": "user", "content": PROMPT}]})
check("/api/chat strömt NDJSON", status == 200 and "ndjson" in headers.get("Content-Type", "")
      and json.loads(body.splitlines()[-1])["done"], body[-80:])
check("falsches Geheimnis trotz laufender Messung: 404", call("/ollama/falsch/api/tags")[0] == 404)
req = urllib.request.Request(BASE + f"/ollama/{geh}/", method="HEAD")
with urllib.request.urlopen(req, timeout=5) as r:
    check("HEAD / am Geheimnis: 200", r.status == 200)
status, body, _ = call("/messzugang", admin=True)
seite = body.decode()
check("Mitschrift zeigt Pfade, nicht den Inhalt", "/api/chat" in seite and "/api/tags" in seite
      and PROMPT not in seite, seite[-400:])
check("in der Mitschrift steht das Geheimnis nicht als Pfad", f"<code>/ollama/{geh}" not in seite)
check("Prompt auch nicht im Speicher der Mitschrift", PROMPT not in json.dumps(app.PROBE.entries()))
check("Kohorten-Seite verweist auf den Messzugang",
      'href="messzugang"' in call("/kohorten", admin=True)[1].decode())
status, body, _ = call("/messzugang", "POST", admin=True, form="aktion=stoppen")
check("Beenden", status == 200 and not app.PROBE.active())
check("danach 404 mit altem Geheimnis", call(f"/ollama/{geh}/api/tags")[0] == 404)
call("/messzugang", "POST", admin=True, form="aktion=leeren")
check("Mitschrift geleert", app.PROBE.entries() == [])

print("\n-- 0.18.1 Fehler der Quelle: error.code als Text")
OR_429 = json.dumps({"error": {"message": "google/gemma:free is temporarily rate-limited upstream.",
                               "code": 429, "metadata": {"provider_name": "Google AI Studio"}},
                     "user_id": "u1"}).encode()
Fake.reject = (429, OR_429)
for stream in (False, True):
    status, body, _ = call("/v1/chat/completions", "POST", key=KEY,
                           body={"model": "chat-default", "stream": stream, "messages": []})
    err = (json.loads(body) or {}).get("error") or {}
    check(f"429 der Quelle kommt als 429 (stream={stream})", status == 429, status)
    check(f"error.code ist Text \"429\" (stream={stream})", err.get("code") == "429", body)
    check(f"Meldung und Zusatz der Quelle bleiben (stream={stream})",
          "rate-limited upstream" in err.get("message", "")
          and err.get("metadata", {}).get("provider_name") == "Google AI Studio", body)
OK_400 = b'{"error":{"code":"invalid_request_error","message":"limit","type":"invalid_request_error"}}'
Fake.reject = (400, OK_400)
status, body, _ = call("/v1/chat/completions", "POST", key=KEY,
                       body={"model": "chat-default", "messages": []})
check("ein Rumpf mit Text-Code bleibt Byte für Byte", status == 400 and body == OK_400, body)
Fake.reject = None
check("relay.error_body: kein JSON bleibt", relay.error_body(b"<html>nein") == b"<html>nein")
check("relay.error_body: error als Text bleibt",
      relay.error_body(b'{"error":"kaputt"}') == b'{"error":"kaputt"}')
check("relay.error_body: type als Zahl wird Text",
      json.loads(relay.error_body(b'{"error":{"type":7,"code":null}}'))["error"] == {"type": "7", "code": None})

print("\n-- 0.19.0 Aufrufe aus dem Browser: Herkünfte je Schlüssel (Spec 0.10 §2.2)")
LH, EXT = "http://localhost:5173", "chrome-extension://" + "abcdefghijklmnopabcdefghijklmnop"
check("parse_origins nimmt die Browser-Formen",
      store.parse_origins(f"{LH}/ https://App.Example.de:8443, {EXT}\nhttp://127.0.0.1")
      == [LH, "https://app.example.de:8443", EXT, "http://127.0.0.1"])
for bad in ("*", "http://example.de", "https://x.de/pfad", "chrome-extension://kurz", "null"):
    try:
        store.parse_origins(bad)
        check(f"Köder {bad!r} abgelehnt", False)
    except ValueError:
        check(f"Köder {bad!r} abgelehnt", True)
PRE = {"Origin": LH, "Access-Control-Request-Method": "POST",
       "Access-Control-Request-Headers": "authorization, content-type, x-stainless-os"}
status, _, h = call("/v1/chat/completions", "OPTIONS", extra=PRE)
check("ohne eingetragene Herkunft: Vorab-Anfrage wie bisher 405, ohne CORS",
      status == 405 and "Access-Control-Allow-Origin" not in h, (status, h))
key_br, _ = store.issue(app.DB, "browser", "test")
status, body, _ = call("/key-origins", "POST", admin=True,
                       form=urllib.parse.urlencode({"label": "browser", "origins": "*"}))
check("„*“ wird abgelehnt, nichts gespeichert",
      "nicht geändert" in body.decode() and store.origins_of(store.find(app.DB, key_br)) == [])
status, body, _ = call("/key-origins", "POST", admin=True,
                       form=urllib.parse.urlencode({"label": "browser", "origins": f"{LH}\n{EXT}"}))
check("Herkünfte gespeichert und auf der Seite", status == 200 and "geändert" in body.decode()
      and LH in body.decode(), body[-300:])
check("Änderung steht in der Prüfspur", any(r["action"] == "key.origins" and r["subject"] == "browser"
      for r in app.DB.execute("SELECT * FROM audit")))
status, _, h = call("/v1/chat/completions", "OPTIONS", extra=PRE)
check("Vorab-Anfrage: 204 mit Herkunft", status == 204 and h.get("Access-Control-Allow-Origin") == LH, h)
check("Vorab-Anfrage erlaubt Authorization und die erfragte Kopfzeile",
      "Authorization" in h.get("Access-Control-Allow-Headers", "")
      and "x-stainless-os" in h.get("Access-Control-Allow-Headers", "")
      and h.get("Access-Control-Allow-Headers", "").lower().count("authorization") == 1, h)
status, _, h = call("/v1/models", key=key_br, extra={"Origin": LH})
check("GET /v1/models mit Schlüssel: Herkunft freigegeben", status == 200
      and h.get("Access-Control-Allow-Origin") == LH and "Origin" in h.get("Vary", ""), h)
status, body, h = call("/v1/chat/completions", "POST", key=key_br, extra={"Origin": EXT},
                       body={"model": "chat-default", "stream": True,
                             "messages": [{"role": "user", "content": "hallo"}]})
check("Strom aus der Erweiterung: Herkunft freigegeben",
      status == 200 and h.get("Access-Control-Allow-Origin") == EXT, (status, h))
status, _, h = call("/v1/models", key=KEY, extra={"Origin": LH})
check("Köder: anderer Schlüssel ohne diese Herkunft -> keine Freigabe",
      status == 200 and "Access-Control-Allow-Origin" not in h, h)
status, _, h = call("/v1/models", key="sk-oaap-erfunden", extra={"Origin": LH})
check("unbekannter Schlüssel: 403, lesbar für eine eingetragene Herkunft",
      status == 403 and h.get("Access-Control-Allow-Origin") == LH, h)
status, _, h = call("/v1/models", key=key_br, extra={"Origin": "http://localhost:9999"})
check("Köder: andere Herkunft -> keine Freigabe", "Access-Control-Allow-Origin" not in h, h)
status, _, h = call("/", admin=True, extra={"Origin": LH})
check("Köder: Betreiberseite nie mit CORS", "Access-Control-Allow-Origin" not in h, h)
store.revoke(app.DB, "browser", "test")
status, _, h = call("/v1/chat/completions", "OPTIONS", extra=PRE)
check("widerrufen: Herkunft fällt aus der Vorab-Anfrage", status == 405
      and "Access-Control-Allow-Origin" not in h, (status, h))

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
