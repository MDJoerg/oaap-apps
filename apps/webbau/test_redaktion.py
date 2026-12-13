"""Tests der Redaktion und der Ausgabe (RFC-0151 Stufe 1). Aufruf: py -3 test_redaktion.py

Drei echte Prozesse: Redaktion, Test-Ausgabe, Produktiv-Ausgabe. Vor jeder Ausgabe ein
kleiner Stellvertreter des Gateways, der -- wie die Plattform für einen App-Client-Schlüssel --
`X-OAAP-User: api:<instanz>.<abo>` setzt. Die Redaktion kennt die Ausgaben nur über
`OAAP_DESTINATION_<NAME>_URL`, wie auf der Plattform.
"""
import hashlib
import http.client
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlencode

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from webbau import forms, model, outlet  # noqa: E402

FAILS, COUNT = [], [0]
TMP = tempfile.mkdtemp(prefix="webbau-red-")
ADMIN = {"X-OAAP-User": "anna", "X-OAAP-Roles": "admin"}
W = dict(ADMIN, **{"X-Webbau": "1"})
FORM_CT = {"Content-Type": "application/x-www-form-urlencoded"}


def check(name, cond, detail=""):
    COUNT[0] += 1
    if not cond:
        FAILS.append(f"{name} {detail}")
        print("FAIL", name, detail)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def req(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    h = dict(headers or {})
    data = None
    if isinstance(body, bytes):
        data = body
    elif body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    c.request(method, path, data, h)
    r = c.getresponse()
    out = r.read()
    return r.status, dict(r.getheaders()), out


PROCS = []


def start(name, mode, extra=None):
    port = free_port()
    d = os.path.join(TMP, name)
    os.makedirs(d, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OAAP_", "WEBBAU_"))}
    env.update(PORT=str(port), WEBBAU_DATA_DIR=d, WEBBAU_MODE=mode, **(extra or {}))
    pr = subprocess.Popen([sys.executable, os.path.join(HERE, "app.py")], cwd=HERE, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    PROCS.append(pr)
    for _ in range(100):
        try:
            if req(port, "GET", "/healthz")[0] == 200:
                return port, d, pr
        except OSError:
            time.sleep(0.1)
    raise SystemExit(f"{name} startet nicht")


class Gate(http.server.BaseHTTPRequestHandler):
    """Stellvertreter des Gateways vor einer Ausgabe: setzt den Benutzer des Abos."""
    protocol_version = "HTTP/1.1"
    target = 0
    user = "api:ausgabe.redaktion"
    seen = []

    def log_message(self, *a):
        pass

    def fwd(self):
        n = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(n) if n else None
        h = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "x-oaap-user", "content-length")}
        h["X-OAAP-User"] = self.user
        type(self).seen.append((self.command, self.path))
        st, hh, out = req(self.target, self.command, self.path, data, h)
        self.send_response(st)
        for k in ("Content-Type",):
            if k in hh:
                self.send_header(k, hh[k])
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_GET = do_POST = do_PUT = fwd


def gate(target, user="api:ausgabe.redaktion"):
    cls = type("G", (Gate,), {"target": target, "user": user, "seen": []})
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv.server_address[1], cls


try:
    # --------------------------------------------------------- Bausteine
    check("Pfad: Startseite", outlet.path_ok("index.html") and outlet.path_ok("training/index.html"))
    check("Pfad: Bild", outlet.path_ok("img/" + "a" * 16 + ".webp"))
    for bad in ("../x", "/index.html", "img/x.svg", "a/b/index.html", "app.py", "img/../site.json",
                "training/evil.html", "edit/index.html"):
        check(f"Pfad abgelehnt: {bad}", not outlet.path_ok(bad))
    for bad, why in ((b'<p>x</p><script>alert(1)</script>', "Skript"),
                     (b'<script type="module">x</script>', "Skript"),
                     (b'<img src="a.png" onerror="x()">', "Ereignis"),
                     (b'<a href=" javascript:alert(1)">x</a>', "javascript"),
                     (b'<iframe src="https://x"></iframe>', "iframe"),
                     (b'<base href="https://evil/">', "base")):
        check(f"D10: {why}", outlet.script_free(bad) != "", bad)
    check("D10: JSON-LD erlaubt", outlet.script_free(
        b'<script type="application/ld+json">{"a":1}</script><a href="/x">online= ja</a>') == "")

    # ----------------------------------------------------- drei Prozesse
    pt_port, pt_dir, _ = start("aus-test", "outlet", {"WEBBAU_SITE_URL": "https://test.verein.example"})
    pp_port, pp_dir, _ = start("aus-prod", "outlet", {"WEBBAU_SITE_URL": "https://www.verein.example"})
    gt_port, GT = gate(pt_port)
    gp_port, GP = gate(pp_port)
    red_port, red_dir, _ = start("redaktion", "office", {
        "OAAP_DESTINATION_AUSGABE_TEST_URL": f"http://127.0.0.1:{gt_port}/",
        "OAAP_DESTINATION_AUSGABE_PROD_URL": f"http://127.0.0.1:{gp_port}/",
        "OAAP_INSTANCE_NAME": "red-claude"})
    single_port, single_dir, _ = start("einzeln", "single")

    # Ausgabe: nur über das Abo
    st, _, b = req(pt_port, "GET", "/_ausgabe/v1/status")
    check("Ausgabe ohne Abo-Benutzer 403", st == 403, (st, b))
    st, _, b = req(pt_port, "GET", "/_ausgabe/v1/status", headers={"X-OAAP-User": "anna", "X-OAAP-Roles": "admin"})
    check("Ausgabe: Person statt Abo 403", st == 403)
    st, _, b = req(gt_port, "GET", "/_ausgabe/v1/status")
    j = json.loads(b)
    check("Ausgabe: Status", st == 200 and j["mode"] == "outlet" and j["site_url"] == "https://test.verein.example"
          and j["live"] == {}, j)
    st, _, b = req(single_port, "GET", "/_ausgabe/v1/status", headers={"X-OAAP-User": "api:x.y"})
    check("Einzeln: keine Ausgabe 404", st == 404)
    st, _, b = req(pt_port, "GET", "/edit/", headers=ADMIN)
    check("Ausgabe: /edit nennt die Rolle", st == 200 and "ist eine Ausgabe" in b.decode())
    st, _, b = req(pt_port, "POST", "/edit/api/publish", {}, W)
    check("Ausgabe: kein Editor-Schreiben", st == 403)
    st, h, b = req(red_port, "GET", "/")
    check("Redaktion: keine Seite", st == 200 and b"Redaktion" in b and b"noindex" in b)
    st, _, b = req(red_port, "GET", "/robots.txt")
    check("Redaktion: robots sperrt", b"Disallow: /" in b)

    # Ziele
    st, _, b = req(red_port, "GET", "/edit/api/targets", headers=ADMIN)
    tv = json.loads(b)
    check("Ziele: zwei Destinationen", [d["name"] for d in tv["available"]] == ["AUSGABE_PROD", "AUSGABE_TEST"], tv)
    st, _, b = req(red_port, "POST", "/edit/api/publish", {}, W)
    check("ohne Ziel kein Veröffentlichen", st == 400 and "Ziel" in json.loads(b)["error"])
    st, _, b = req(red_port, "POST", "/edit/api/targets", {"test": "AUSGABE_TEST", "production": "AUSGABE_TEST"}, W)
    check("Ziele: zweimal dieselbe abgelehnt", st == 400)
    st, _, b = req(red_port, "POST", "/edit/api/targets", {"test": "NIX", "production": ""}, W)
    check("Ziele: ungebundene abgelehnt", st == 400 and "nicht gebunden" in json.loads(b)["error"])
    st, _, b = req(red_port, "POST", "/edit/api/targets", {"test": "AUSGABE_TEST", "production": "AUSGABE_PROD"}, W)
    j = json.loads(b)
    check("Ziele gespeichert", st == 200 and j["targets"]["test"] == "AUSGABE_TEST"
          and j["targets_view"]["roles"]["test"]["status"]["mode"] == "outlet", j)
    st, _, b = req(red_port, "GET", "/edit/", headers=ADMIN)
    check("Editor: Reiter Ziele", b'data-tab="targets"' in b and b'id="promote"' in b)

    # ein Formular in den Entwurf
    st, _, b = req(red_port, "GET", "/edit/api/site", headers=ADMIN)
    s = json.loads(b)["site"]
    st, _, b = req(red_port, "POST", "/edit/api/op", {"op": "add_block", "page": "", "type": "form", "at": 1,
                                                       "_new": 1}, W)
    s = json.loads(b)["site"]
    fid = s["pages"][0]["blocks"][1]["id"]

    # Veröffentlichen geht auf Test
    st, _, b = req(red_port, "POST", "/edit/api/publish", {}, W)
    j = json.loads(b)
    check("Veröffentlichen → Test", st == 200 and j["site"]["published"]["target"] == "test"
          and j["targets"]["live"]["test"]["url"] == "https://test.verein.example", (st, b[:300]))
    v1 = j["targets"]["live"]["test"]["version"]
    st, h, b = req(pt_port, "GET", "/")
    page_t = b.decode()
    check("Test: Band, noindex, Canonical der Test-Adresse", st == 200 and "Testfassung" in page_t
          and 'name="robots" content="noindex"' in page_t
          and 'href="https://test.verein.example/"' in page_t, page_t[:400])
    check("Test: Skriptverbot im Kopf", "script-src 'none'" in h.get("Content-Security-Policy", ""))
    st, _, b = req(pt_port, "GET", "/robots.txt")
    check("Test: robots sperrt", b"Disallow: /" in b)
    check("Test: keine Sitemap", req(pt_port, "GET", "/sitemap.xml")[0] == 404)
    st, _, b = req(pp_port, "GET", "/")
    check("Produktiv: noch Platzhalter", b"Hier entsteht" in b)
    st, _, b = req(gt_port, "GET", "/_ausgabe/v1/status")
    live = json.loads(b)["live"]
    check("Test: Stand nennt Fassung und Redaktion", live["version"] == v1 and live["role"] == "test"
          and live["office"] == "red-claude", live)
    check("Redaktion hält keine Seite", not os.path.exists(os.path.join(red_dir, "public")))

    # Formular auf Test verschickt nichts
    GOOD = {"p": "", "b": fid, "website": "", "name": "Max Muster", "email": "max@example.org",
            "phone": "", "message": "Hallo", "consent": "1"}
    st, h, _ = req(pt_port, "POST", "/_form/send", urlencode(GOOD).encode(), FORM_CT)
    check("Test-Formular: Danke mit t=1", st == 303 and h.get("Location", "").endswith("&t=1"), (st, h))
    st, _, b = req(pt_port, "GET", h.get("Location", "/"))
    check("Test-Formular: sagt es", "nichts verschickt" in b.decode())
    check("Test-Formular: kein Ausgang", not os.path.exists(os.path.join(pt_dir, "outbox"))
          or not os.listdir(os.path.join(pt_dir, "outbox")))

    # Übernehmen auf Produktiv
    GP.seen.clear()
    st, _, b = req(red_port, "POST", "/edit/api/promote", {}, W)
    j = json.loads(b)
    check("Übernehmen", st == 200 and j["targets"]["live"]["production"]["version"] == v1, b[:300])
    st, h, b = req(pp_port, "GET", "/")
    page_p = b.decode()
    check("Produktiv: ohne Band, indexierbar, eigene Adresse", "Testfassung" not in page_p
          and 'content="noindex"' not in page_p and 'href="https://www.verein.example/"' in page_p)
    st, _, b = req(pp_port, "GET", "/robots.txt")
    check("Produktiv: robots erlaubt", b"Allow: /" in b and b"Sitemap: https://www.verein.example/sitemap.xml" in b)
    check("Produktiv: Sitemap", req(pp_port, "GET", "/sitemap.xml")[0] == 200)
    check("Produktiv: kein Lesen fremder Pfade", req(pp_port, "GET", "/published.json")[0] == 404)
    st, _, b = req(red_port, "POST", "/edit/api/promote", {}, W)
    plans = [x for x in GP.seen if x[1].endswith("/plan")]
    check("zweimal übernehmen geht (gleiche Fassung)", st == 200)

    # eine Änderung: nur Geändertes wandert
    req(red_port, "POST", "/edit/api/op", {"op": "set_design", "site_name": "TV Neu"}, W)
    req(red_port, "POST", "/edit/api/publish", {}, W)
    GP.seen.clear()
    st, _, b = req(red_port, "POST", "/edit/api/promote", {}, W)
    res = json.loads(b)["result"]
    blobs = [x for x in GP.seen if x[0] == "PUT"]
    check("nur Geändertes übertragen", st == 200 and 0 < res["sent"] < res["total"] and len(blobs) == res["sent"], res)
    check("Produktiv zeigt Änderung", b"TV Neu" in req(pp_port, "GET", "/")[2])

    # Test ≠ Produktiv: Übernehmen schickt die Test-Fassung, nicht den Entwurf
    req(red_port, "POST", "/edit/api/op", {"op": "set_design", "site_name": "Nur im Entwurf"}, W)
    req(red_port, "POST", "/edit/api/promote", {}, W)
    check("Übernehmen nimmt nie den Entwurf", b"Nur im Entwurf" not in req(pp_port, "GET", "/")[2])

    # Ausgabe prüft selbst: Skript, falscher Pfad, falsche Prüfsumme -- alte Seite bleibt
    before = req(pp_port, "GET", "/")[2]
    evil = b"<!doctype html><p>x</p><script>alert(1)</script>"
    pub = json.dumps({"pages": [], "design": {}}).encode()
    files = [{"path": "index.html", "sha256": hashlib.sha256(evil).hexdigest(), "size": len(evil)},
             {"path": "published.json", "sha256": hashlib.sha256(pub).hexdigest(), "size": len(pub)}]
    st, _, b = req(gp_port, "POST", "/_ausgabe/v1/plan", {"version": "20261213-120000", "role": "production",
                                                           "office": "x", "files": files})
    check("Plan angenommen", st == 200)
    st, _, b = req(gp_port, "PUT", "/_ausgabe/v1/blob/" + "0" * 64, b"x")
    check("Datei außerhalb des Plans abgelehnt", st == 400)
    st, _, b = req(gp_port, "PUT", "/_ausgabe/v1/blob/" + files[0]["sha256"], evil[:-1] + b"!")
    check("falsche Prüfsumme abgelehnt", st == 400 and "Prüfsumme" in json.loads(b)["error"])
    req(gp_port, "PUT", "/_ausgabe/v1/blob/" + files[0]["sha256"], evil)
    req(gp_port, "PUT", "/_ausgabe/v1/blob/" + files[1]["sha256"], pub)
    st, _, b = req(gp_port, "POST", "/_ausgabe/v1/activate", {"version": "20261213-120000"})
    check("Skript abgelehnt (D10)", st == 400 and "Skript" in json.loads(b)["error"], b)
    check("alte Seite bleibt", req(pp_port, "GET", "/")[2] == before)
    st, _, b = req(gp_port, "POST", "/_ausgabe/v1/plan", {"version": "20261213-120001", "role": "production",
                                                           "files": [{"path": "../app.py", "sha256": "0" * 64,
                                                                      "size": 1}]})
    check("Pfad außerhalb abgelehnt", st == 400 and "nimmt die Ausgabe nicht an" in json.loads(b)["error"])
    big = [{"path": f"img/{i:016x}.webp", "sha256": "0" * 64, "size": 1} for i in range(outlet.MAX_FILES + 1)]
    st, _, b = req(gp_port, "POST", "/_ausgabe/v1/plan", {"version": "20261213-120002", "role": "production",
                                                           "files": big})
    check("zu viele Dateien abgelehnt", st == 400)

    # Stimmen warten bei Produktiv, entschieden wird in der Redaktion
    st, _, b = req(red_port, "POST", "/edit/api/op", {"op": "add_block", "page": "", "type": "quotes", "at": 1}, W)
    qb = json.loads(b)["site"]["pages"][0]["blocks"][1]
    req(red_port, "POST", "/edit/api/publish", {}, W)
    req(red_port, "POST", "/edit/api/promote", {}, W)
    pv = forms.Voices(os.path.join(pp_dir, "voices.json"))
    vid = pv.add({"slug": ""}, {"id": qb["id"]}, {"name": "Carla", "role": "", "stars": "5", "text": "Super"})
    st, _, b = req(red_port, "GET", "/edit/api/voices", headers=ADMIN)
    vs = json.loads(b)["voices"]
    check("Redaktion sieht Stimme der Ausgabe", len(vs) == 1 and vs[0]["id"] == vid and vs[0]["ok"], vs)
    st, _, b = req(red_port, "POST", "/edit/api/voice", {"id": vid, "action": "accept"}, W)
    j = json.loads(b)
    check("Freigabe: in den Entwurf, weg bei der Ausgabe", st == 200 and pv.all() == []
          and any(it.get("name") == "Carla" for b_ in j["site"]["pages"][0]["blocks"] if b_["id"] == qb["id"]
                  for it in b_["items"]) and j["history"]["undo_label"] == "Stimme freigegeben", b[:300])
    vid2 = pv.add({"slug": ""}, {"id": "gibt-es-nicht"}, {"name": "Dora", "role": "", "stars": "", "text": "x"})
    st, _, b = req(red_port, "POST", "/edit/api/voice", {"id": vid2, "action": "accept"}, W)
    check("Freigabe scheitert: Stimme zurück bei der Ausgabe", st == 400 and [x["id"] for x in pv.all()] == [vid2])
    st, _, b = req(red_port, "POST", "/edit/api/voice", {"id": vid2, "action": "reject"}, W)
    check("Ablehnen: weg", st == 200 and pv.all() == [])

    # Widerruf (Stellvertreter): ohne Abo-Benutzer kommt die Redaktion nicht mehr durch
    GT.user = "anna"
    st, _, b = req(red_port, "POST", "/edit/api/publish", {}, W)
    check("Widerruf: Veröffentlichen scheitert mit Satz", st == 400 and "Ausgabe Test" in json.loads(b)["error"], b)
    GT.user = "api:ausgabe.redaktion"

    # Lösen: die Produktiv-Ausgabe wird wieder eine Instanz mit Editor
    sl_port, sl_dir, _ = start("geloest", "single")
    shutil.copyfile(os.path.join(pp_dir, "published.json"), os.path.join(sl_dir, "published.json"))
    st, _, b = req(sl_port, "GET", "/edit/api/site", headers=ADMIN)
    check("Lösen: letzte Fassung wird Entwurf", st == 200 and json.loads(b)["site"]["design"]["site_name"] == "Nur im Entwurf",
          b[:200])
finally:
    for pr in PROCS:
        pr.terminate()
    for pr in PROCS:
        try:
            pr.wait(5)
        except subprocess.TimeoutExpired:
            pr.kill()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"{COUNT[0] - len(FAILS)}/{COUNT[0]} ok")
sys.exit(1 if FAILS else 0)
