#!/usr/bin/env python3
"""The app odata-mcp end to end: app.py as a process-local server, a fake destination
(stands in for connect + SAP) that checks the person's assertion (RFC-0066 Form A).

Admin reads $metadata as herself, saves a curation; the MCP door lists only approved
tools; a call goes out with the caller's assertion; a user cannot curate; audit lines
carry no field values; health says what is there.

Run: py -3 test_app.py
"""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "lib"))   # appframe from lib/ when the copy is missing

from test_fixtures import V2  # noqa: E402

ok_n = fail_n = 0


def ok(label, cond, detail=""):
    global ok_n, fail_n
    if cond:
        ok_n += 1
        print(f"PASS  {label}")
    else:
        fail_n += 1
        print(f"FAIL  {label} {detail}")


SEEN = []
SAP_USERS = {"ASSERTION-ADMIN": "ADMIN", "ASSERTION-ANNA": "ANNA", "ASSERTION-BERT": "BERT"}
PATH = "/sap/opu/odata/sap/LOG_SRV/"


class FakeDestination(BaseHTTPRequestHandler):
    """connect + SAP in one: no assertion → connect's refusal; BERT has no SAP rights."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        asrt = self.headers.get("X-OAAP-User-Assertion") or ""
        SEEN.append((self.path, asrt, self.headers.get("Accept"), self.headers.get("Cookie")))
        user = SAP_USERS.get(asrt)
        if not user:
            return self.reply(403, {"error": "Diese Person hat keinen SAP-Benutzer für diese Destination."})
        bare = urllib.parse.urlparse(self.path).path
        if bare == PATH + "$metadata":
            if self.headers.get("Accept") != "application/xml":
                return self.reply(406, {"error": "not acceptable"})
            return self.reply(200, V2, "application/xml")
        if bare.startswith("/sap/opu/odata/IWFND/CATALOGSERVICE"):
            return self.reply(403, {"error": {"message": {"value": "no catalog"}}})
        if bare == PATH + "LogSet":
            if user == "BERT":
                return self.reply(403, {"error": {"message": {"value": "No authorization for LogSet"}}})
            return self.reply(200, {"d": {"__count": "2", "results": [
                {"__metadata": {"uri": "https://DEMO.BRANDEIS.DE:50001/x"}, "LogHandle": "L1", "Severity": "E",
                 "CreatedAt": "/Date(1765497600000)/", "Text": "geheim"},
                {"LogHandle": "L2", "Severity": "W", "CreatedAt": None, "Text": "t2"}]}})
        return self.reply(404, {"error": {"message": {"value": "nope"}}})

    def reply(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


dest = ThreadingHTTPServer(("127.0.0.1", 0), FakeDestination)
threading.Thread(target=dest.serve_forever, daemon=True).start()

DATA = tempfile.mkdtemp(prefix="odata-mcp-")
os.environ.update({"ODATA_DATA_DIR": DATA, "OAAP_DESTINATION_ODATA_URL": f"http://127.0.0.1:{dest.server_port}",
                   "ODATA_SERVICE_PATH": PATH, "ODATA_CLIENT": "001", "PORT": "0"})
import app  # noqa: E402

srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"

ADMIN = {"X-OAAP-User-Id": "u-admin", "X-OAAP-User": "admin", "X-OAAP-Display-Name": "Ada Admin",
         "X-OAAP-Roles": "user,tenant_admin", "X-OAAP-User-Assertion": "ASSERTION-ADMIN"}
ANNA = {"X-OAAP-User-Id": "u-anna", "X-OAAP-User": "anna", "X-OAAP-Roles": "user",
        "X-OAAP-User-Assertion": "ASSERTION-ANNA"}
BERT = dict(ANNA, **{"X-OAAP-User-Id": "u-bert", "X-OAAP-User-Assertion": "ASSERTION-BERT"})


def req(method, path, headers=None, data=None, ctype=None):
    h = dict(headers or {})
    if ctype:
        h["Content-Type"] = ctype
    r = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")


def form(path, fields, headers=ADMIN):
    return req("POST", path, headers, urllib.parse.urlencode(fields, doseq=True).encode(),
               "application/x-www-form-urlencoded")


def rpc(method, params=None, headers=ANNA):
    msg = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        msg["params"] = params
    st, body = req("POST", "/mcp", headers, json.dumps(msg).encode(), "application/json")
    return st, (json.loads(body) if body else None)


st, body = req("GET", "/healthz")
h = json.loads(body)
ok("healthz ohne Metadaten", st == 200 and h["metadata"] is False and h["tools"] == 0)
st, body = req("GET", "/", ADMIN)
ok("Admin-Seite: noch keine Metadaten", st == 200 and "Metadaten lesen" in body and "Noch keine Metadaten" in body)
st, body = req("GET", "/", dict(ANNA, **{"X-OAAP-Display-Name": "Anna%20M%C3%BCller"}))
ok("Personen-Seite: kein Lesen, Hinweis auf admin mit Namen und Rollen",
   st == 200 and "Metadaten lesen</button>" not in body and "Rolle <code>admin</code>" in body
   and "Anna Müller" in body and "Rollen: user" in body, body[-600:])
st, body = req("GET", "/", ANNA)
ok("Nutzerseite ohne Freigabe-Formular", st == 200 and "speichern" not in body and "als Sie selbst" in body)
st, _ = form("/lesen", {}, ANNA)
ok("Nutzer darf keine Metadaten lesen lassen", st == 403)
st, _ = form("/lesen", {}, dict(ADMIN, Origin="https://evil.example"))
ok("fremde Herkunft abgelehnt", st == 403)

st, body = form("/lesen", {})
ok("Admin liest Metadaten", st == 200 and "Metadaten gelesen: V2, 3 Entitätsmengen" in body, body[:300])
meta_calls = [s for s in SEEN if "$metadata" in s[0]]
ok("$metadata als die Admin, mit XML und sap-client", meta_calls and meta_calls[-1][1] == "ASSERTION-ADMIN"
   and meta_calls[-1][2] == "application/xml" and "sap-client=001" in meta_calls[-1][0])
ok("Katalog nicht lesbar: Hinweis auf der Seite", "only from $metadata" in body)
ok("nach dem Lesen nichts freigegeben", rpc("tools/list")[1]["result"]["tools"] == [])
ok("Seite zeigt Mengen, Wertehilfen getrennt, Aktion für Stufe 2",
   "LogSet" in body and "Wertehilfen" in body and "kommt mit Stufe 2" in body and "DeleteOld" in body)

st, body = form("/speichern", {"set:LogSet:search": "1", "set:LogSet:get": "1",
                               "field:LogSet:Severity": "1", "field:LogSet:CreatedAt": "1",
                               "field:LogSet:SearchFrom": "1", "col:LogSet:Severity": "1",
                               "col:LogSet:CreatedAt": "1", "col:LogSet:LogHandle": "1", "op:GetStats": "1"})
ok("Freigabe gespeichert", st == 200 and "Freigabe gespeichert (Stand 1, 3 Werkzeuge)" in body, body[:400])
st, lst = rpc("tools/list")
names = [t["name"] for t in lst["result"]["tools"]]
ok("MCP listet nur Freigegebenes", names == ["log_search", "log_get", "get_stats"], names)
st, body = req("GET", "/werkzeuge", ANNA)
ok("Werkzeugseite zeigt Beschreibung", st == 200 and "log_search" in body and "Eingabeschema" in body)

n = len(SEEN)
st, r = rpc("tools/call", {"name": "log_search", "arguments": {
    "filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-12-01"}]}})
res = r["result"]
ok("Aufruf als Anna", not res["isError"] and SEEN[-1][1] == "ASSERTION-ANNA" and len(SEEN) == n + 1, res)
ok("kein Cookie an die Destination", SEEN[-1][3] is None)
ok("nur freigegebene Spalten, keine SAP-Adresse, kein nicht freigegebenes Feld",
   set(res["structuredContent"]["rows"][0]) <= {"LogHandle", "Severity", "CreatedAt"}
   and "DEMO.BRANDEIS" not in json.dumps(res) and "geheim" not in json.dumps(res))
st, r = rpc("tools/call", {"name": "log_search", "arguments": {
    "filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-12-01"}]}}, BERT)
ok("Bert: SAP lehnt für ihn ab, als Werkzeugergebnis", r["result"]["isError"]
   and "No authorization for LogSet" in r["result"]["content"][0]["text"] and SEEN[-1][1] == "ASSERTION-BERT")
st, r = rpc("tools/call", {"name": "log_search", "arguments": {
    "filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-12-01"}]}},
    {"X-OAAP-User-Id": "u-nobody", "X-OAAP-Roles": "user"})
ok("ohne Zusicherung: Ablehnung von connect durchgereicht", r["result"]["isError"]
   and "keinen SAP-Benutzer" in r["result"]["content"][0]["text"])
st, r = rpc("tools/call", {"name": "log_search", "arguments": {}}, {"X-OAAP-Roles": "user"})
ok("ohne Person kein Aufruf", r["result"]["isError"] and "No person" in r["result"]["content"][0]["text"])

audit = [json.loads(x) for x in open(os.path.join(DATA, "calls.jsonl"), encoding="utf-8")]
ok("Prüfspur je Aufruf mit Person und Status, ohne Werte",
   len(audit) >= 3 and audit[0]["person"] == "u-anna" and audit[0]["status"] == 200
   and audit[1]["status"] == 403 and "geheim" not in open(os.path.join(DATA, "calls.jsonl"), encoding="utf-8").read())
cur = json.load(open(os.path.join(DATA, "curation.json"), encoding="utf-8"))
ok("Freigabe mit Person und Stand", cur["updated_by"] == "Ada Admin" and cur["revision"] == 1)

# the service changes: a field vanishes → tools of that set go off until saved again
m = json.load(open(os.path.join(DATA, "model.json"), encoding="utf-8"))
del m["entity_types"]["Log"]["properties"]["Severity"]
m["source"]["hash"] = "changed"
open(os.path.join(DATA, "model.json"), "w", encoding="utf-8").write(json.dumps(m))
h = json.loads(req("GET", "/healthz")[1])
ok("geänderter Dienst in healthz", h["service_changed"] is True and h["problems"] == 1)
ok("Werkzeuge mit verschwundenem Feld aus", [t["name"] for t in rpc("tools/list")[1]["result"]["tools"]] == ["get_stats"])
st, body = req("GET", "/", ADMIN)
ok("Seite sagt: Dienst geändert", "Der Dienst hat sich geändert" in body and "Severity" in body)

st, _ = req("GET", "/mcp")
ok("GET /mcp → 405", st == 405)
st, _ = req("POST", "/mcp", ANNA, b"x", "text/plain")
ok("MCP nur JSON", st == 415)

srv.shutdown()
dest.shutdown()
print(f"\n{ok_n} bestanden, {fail_n} fehlgeschlagen")
print("ALLE PRUEFUNGEN BESTANDEN" if not fail_n else "FEHLGESCHLAGEN")
sys.exit(1 if fail_n else 0)
