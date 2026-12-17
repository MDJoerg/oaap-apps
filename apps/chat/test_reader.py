"""Tests der Lesesicht (0.35.0, I-97 Teil 2): reader.py allein und die App gegen
eine nachgebaute Plattform mit zwei Sichten (Hilfe; zwei Wikis, eines umbenannt).

Aufruf: py -3 test_reader.py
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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
RESULTS = []


def check(name, ok, info=None):
    RESULTS.append(bool(ok))
    print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok or info is None else f"  {info!r}"[:600]))


# ------------------------------------------------------------ reader.py allein
import reader  # noqa: E402

HELP = ["help_products", "help_topics", "help_search", "help_read"]
WIKI = ["stores_about", "stores_areas", "stores_stores", "stores_list", "stores_read", "stores_search",
        "stores_write", "stores_entry"]
c = reader.classify(HELP + WIKI + ["list_projects"])
check("classify: Hilfe und ein Wiki in einer Sicht, nur die bekannten lesenden Werkzeuge",
      c["help"] and c["help"]["read"] == "help_read" and len(c["wiki"]) == 1
      and set(c["wiki"][0]) - {"_prefix"} == {"areas", "stores", "list", "read", "search", "entry"}, c)
c = reader.classify(["wiki2_" + n for n in WIKI] + WIKI)
check("classify: ein umbenannter zweiter Server ist eine eigene Quelle",
      [g["_prefix"] for g in c["wiki"]] == ["", "wiki2"] and c["wiki"][1]["read"] == "wiki2_stores_read", c)
check("classify: ohne help_read keine Hilfe, ohne stores_read kein Wiki",
      reader.classify(["help_topics", "help_search", "stores_stores", "stores_list"]) == {"help": None, "wiki": []})
src = reader.sources([("gw1", "a", HELP), ("gw1", "b", HELP + WIKI), ("gw1", "c", WIKI)])
check("sources: Hilfe einmal (erste Sicht), mit allen Sichten, die sie tragen",
      src["help"]["view"] == "a" and src["help"]["views"] == ["gw1/a", "gw1/b"], src["help"])
check("sources: dasselbe Wiki in zwei Sichten nur einmal, beide Sichten genannt",
      len(src["wiki"]) == 1 and src["wiki"][0]["views"] == ["gw1/b", "gw1/c"]
      and src["wiki"][0]["title"] == "Wiki", src["wiki"])
pub = reader.public(src)
check("public: keine Werkzeugnamen, keine internen Schlüssel",
      [p["id"] for p in pub] == ["help", "wiki:gw1/b:"] and "help_read" not in json.dumps(pub)
      and "_key" not in json.dumps(pub), pub)
kind, s = reader.find(src, "wiki:gw1/b:")
check("call_of: Kurzname -> Werkzeug, fremde Argumente fallen weg",
      reader.call_of(kind, s, "read", {"store": "1", "path": "/a", "text": "x"}) ==
      ("stores_read", {"store": "1", "path": "/a"}))
for op in ("write", "folder", "create_store", "about"):
    try:
        reader.call_of(kind, s, op, {})
        check(f"call_of: {op} abgelehnt", False)
    except reader.Refused:
        check(f"call_of: {op} abgelehnt (nur lesende Verben)", True)
try:
    reader.call_of(kind, s, "search", {"store": {"x": 1}, "query": "a"})
    check("call_of: Objekt als Argument abgelehnt", False)
except reader.Refused:
    check("call_of: Objekt als Argument abgelehnt", True)
try:
    reader.find(src, "wiki:gw1/x:")
    check("find: unbekannte Quelle abgelehnt", False)
except reader.Refused:
    check("find: unbekannte Quelle abgelehnt", True)
check("result_doc: JSON im Text, Fehler, Text ohne JSON",
      reader.result_doc([{"result": {"content": [{"type": "text", "text": '{"a": 1}'}]}}]) == ({"a": 1}, "")
      and reader.result_doc([{"result": {"content": [{"type": "text", "text": "nein"}], "isError": True}}]) == (None, "nein")
      and reader.result_doc([{"error": {"message": "weg"}}]) == (None, "weg")
      and reader.result_doc([{"result": {"content": [{"type": "text", "text": "frei"}]}}]) == ({"text": "frei"}, ""))

DIRTY = ('<h2 id="anfang" onclick="x()">Anfang</h2><p style="color:red">Hallo <b>Welt</b>'
         '<script>alert(1)</script><a href="javascript:alert(1)">böse</a> <a href="https://x.example/a?b=1&c=2">gut</a>'
         '<img src="https://wiki/x.png" alt="Plan" onerror="alert(2)"><iframe src="https://e"></iframe>'
         '<style>p{}</style><table><tr><td colspan="2" class="x">z</td></tr></table>&lt;b&gt;'
         '<svg><script>alert(3)</script></svg><unknown>rest</unknown></p><div><p>offen')
clean = reader.clean_html(DIRTY)
check("clean_html: kein Skript, kein Ereignis, kein javascript:, kein iframe/style/svg",
      all(x not in clean.lower() for x in ("<script", "alert", "onclick", "onerror", "javascript:", "<iframe",
                                           "<style", "<svg", "style=", 'class="x"')), clean)
check("clean_html: erlaubte Tags, sichere Links mit noopener, Zellen-Attribute, Überschrift-id",
      '<h2 id="anfang">' in clean and "<b>Welt</b>" in clean and 'href="https://x.example/a?b=1&amp;c=2"' in clean
      and 'rel="noopener noreferrer"' in clean and '<td colspan="2">' in clean and ">böse</a>" in clean, clean)
check("clean_html: Bild wird ein Hinweis, Text bleibt Text, unbekannte Tags fallen weg, offene Tags geschlossen",
      "[Bild: Plan – im Wiki ansehen]" in clean and "&lt;b&gt;" in clean and "rest" in clean
      and "<unknown" not in clean and clean.endswith("</p></div>"), clean)
check("tidy: nur Wiki-HTML wird gesäubert",
      reader.tidy("wiki", "read", {"format": "html", "text": "<script>x</script><p>a</p>"})["text"] == "<p>a</p>"
      and reader.tidy("wiki", "read", {"format": "markdown", "text": "<b>"})["text"] == "<b>"
      and reader.tidy("help", "read", {"markdown": "<script>"})["markdown"] == "<script>")

# ------------------------------------------------------ nachgebaute Plattform
CK = "client-key-r"
CALLS = []         # (Sicht, Werkzeug, Argumente, Assistent, Zusicherung)
LISTS = []         # (Person, Sicht) je tools/list
VIEWS_OF = {"anna": ["hilfe", "werk", "zu"], "bert": ["leer"]}
TOOLS_OF = {"hilfe": HELP + ["list_projects"], "werk": WIKI + ["wiki2_" + n for n in WIKI],
            "leer": ["list_projects"]}
PAGE_HTML = '<p>Satzung</p><script>alert(1)</script><img src="/uploads/a.png">'


def answer(view, name, args):
    if name == "help_products":
        return {"products": [{"product": "oaap", "title": "OAAP", "documents": 2}]}
    if name == "help_topics":
        return {"oaap-docs": [{"id": "a/b", "title": "B", "product": "oaap", "kind": "faq"}]}
    if name == "help_read":
        return {"id": args.get("id"), "title": "B", "markdown": "# B\n\nText <script>x</script>",
                "link": "https://help.example/a/b"}
    if name == "help_search":
        return {"count": 1, "hits": [{"id": "a/b", "title": "B", "snippet": "x"}]}
    if name.endswith("stores_stores"):
        return {"stores": [{"id": "1" if name == "stores_stores" else "9", "title": "Vereinsbuch"}]}
    if name.endswith("stores_read"):
        return {"store": args["store"], "path": args["path"], "title": "Satzung", "format": "html",
                "text": PAGE_HTML, "url": "https://wiki.example/books/a/page/satzung"}
    return {"ok": name}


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

    def person(self):
        a = self.headers.get("X-OAAP-Act-Assertion", "")
        return a.split("-")[1] if a.startswith("ZS-") else ""

    def do_GET(self):
        if self.path == "/gw" and self.headers.get("Authorization") == "Bearer " + CK:
            port = self.server.server_address[1]
            return self.reply(200, {"v": 1, "gateways": [{"name": "gw1", "via": f"http://127.0.0.1:{port}/via/gw1"}]})
        if self.path == "/via/gw1/_views":
            p = self.person()
            if self.headers.get("Authorization") != "Bearer " + CK or not p:
                return self.reply(401, {})
            rows = [{"name": v, "ok": True, "reason": "", "tools": len(TOOLS_OF.get(v, [])) or 1}
                    for v in VIEWS_OF.get(p, [])]
            rows.append({"name": "gesperrt", "ok": False, "reason": "kein Profil", "tools": 4})
            return self.reply(200, {"v": 1, "views": rows})
        self.reply(401, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        p = self.person()
        if self.headers.get("Authorization") != "Bearer " + CK or not p or not self.path.startswith("/via/gw1/"):
            return self.reply(401, {})
        view = self.path[len("/via/gw1/"):]
        if view == "zu":
            return self.reply(403, {"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": "Ampel"}})
        if view not in VIEWS_OF.get(p, []):
            return self.reply(403, {"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": "nicht deine"}})
        m = body.get("method")
        if m == "initialize":
            return self.reply(200, {"jsonrpc": "2.0", "id": 1, "result": {}}, [("Mcp-Session-Id", f"S-{p}-{view}")])
        if m == "notifications/initialized":
            return self.reply(202, {})
        if self.headers.get("Mcp-Session-Id") != f"S-{p}-{view}":
            return self.reply(404, {})
        if m == "tools/list":
            LISTS.append((p, view))
            return self.reply(200, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [
                {"name": n, "inputSchema": {"type": "object"}} for n in TOOLS_OF.get(view, [])]}})
        if m == "tools/call":
            prm = body["params"]
            CALLS.append((view, prm["name"], prm["arguments"], self.headers.get("X-OAAP-Assistant"),
                          self.headers.get("X-OAAP-Act-Assertion")))
            if prm["name"] == "help_read" and prm["arguments"].get("id") == "fehlt":
                return self.reply(200, {"jsonrpc": "2.0", "id": 2, "result": {
                    "content": [{"type": "text", "text": "Dokument nicht gefunden."}], "isError": True}})
            return self.reply(200, {"jsonrpc": "2.0", "id": 2, "result": {"content": [
                {"type": "text", "text": json.dumps(answer(view, prm["name"], prm["arguments"]))}]}})
        self.reply(404, {})


fake = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=fake.serve_forever, daemon=True).start()
FP = fake.server_address[1]
DATA = tempfile.mkdtemp(prefix="chat-reader-")
os.environ.update({"CHAT_DATA_DIR": DATA, "OAAP_MCP_CLIENT_KEY": CK, "OAAP_MCP_CLIENT_URL": f"http://127.0.0.1:{FP}/gw",
                   "CHAT_ASSISTANT": json.dumps({"id": "hilfe", "title": "Hilfe", "view": "hilfe",
                                                 "system": "Du hilfst."})})
import app  # noqa: E402

srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"
N = {"n": 0}


def req(method, path, body=None, person="anna", assertion=True):
    h = {"Content-Type": "application/json"}
    if person:
        h.update({"X-OAAP-User-Id": "id-" + person, "X-OAAP-User": person, "X-OAAP-Roles": "user"})
    if assertion:
        N["n"] += 1
        h["X-OAAP-User-Assertion"] = f"ZS-{person}-{N['n']}"
    r = urllib.request.Request(BASE + path, method=method, headers=h,
                               data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


st, _ = req("GET", "/api/read/sources", person=None)
check("app: ohne Person 401", st == 401)
st, r = req("GET", "/api/read/sources", assertion=False)
check("app: ohne Zusicherung keine Quellen, ein Satz", st == 200 and r["sources"] == [] and r["error"], r)
st, r = req("GET", "/api/read/sources")
ids = [s["id"] for s in r.get("sources", [])]
check("app: Hilfe und zwei Wikis (eines umbenannt), gesperrte und abweisende Sicht übergangen",
      st == 200 and ids == ["help", "wiki:gw1/werk:", "wiki:gw1/werk:wiki2"] and r["error"] == ""
      and [s["title"] for s in r["sources"]][1:] == ["Wiki · werk", "Wiki · wiki2"]
      and all(v != "gesperrt" for _p, v in LISTS), r)
check("app: die Hilfe trägt die Sicht hilfe (für „Dazu fragen“)", r["sources"][0]["views"] == ["gw1/hilfe"], r)
n_lists = len(LISTS)
req("GET", "/api/read/sources")
check("app: zweiter Abruf aus dem Gedächtnis, kein neues tools/list", len(LISTS) == n_lists, LISTS)
req("GET", "/api/read/sources?fresh=1")
check("app: fresh=1 fragt die Sichten neu", len(LISTS) > n_lists, LISTS)

st, r = req("POST", "/api/read/call", {"source": "help", "op": "products"})
check("app: Hilfsprodukte über help_products, als anna, Vermerk chat-lesen",
      st == 200 and r["data"]["products"][0]["product"] == "oaap" and CALLS[-1][:2] == ("hilfe", "help_products")
      and CALLS[-1][3] == "chat-lesen" and CALLS[-1][4].startswith("ZS-anna-"), (r, CALLS[-1:]))
st, r = req("POST", "/api/read/call", {"source": "help", "op": "read", "args": {"id": "a/b", "x": 1}})
check("app: help_read mit nur erlaubten Argumenten; Markdown bleibt roh (der Browser macht es sicher)",
      st == 200 and CALLS[-1][1:3] == ("help_read", {"id": "a/b"}) and "<script>" in r["data"]["markdown"], (r, CALLS[-1:]))
st, r = req("POST", "/api/read/call", {"source": "help", "op": "read", "args": {"id": "fehlt"}})
check("app: Fehler des Werkzeugs kommt als Satz (422)", st == 422 and r["error"] == "Dokument nicht gefunden.", r)
st, r = req("POST", "/api/read/call", {"source": "wiki:gw1/werk:wiki2", "op": "read",
                                       "args": {"store": "9", "path": "/satzung"}})
check("app: Wiki-Seite über den umbenannten Server, HTML gesäubert",
      st == 200 and CALLS[-1][1] == "wiki2_stores_read" and "<script" not in r["data"]["text"]
      and "<p>Satzung</p>" in r["data"]["text"] and "im Wiki ansehen" in r["data"]["text"], r)
n_calls = len(CALLS)
st, r = req("POST", "/api/read/call", {"source": "wiki:gw1/werk:", "op": "write",
                                       "args": {"store": "1", "path": "/x", "text": "neu"}})
check("app: schreiben abgelehnt, nichts erreicht das Gateway", st == 404 and len(CALLS) == n_calls, r)
st, r = req("POST", "/api/read/call", {"source": "wiki:gw1/werk:", "op": "read"}, person="bert")
check("app: bert erreicht anna's Wiki nicht (eigene Quellen je Person)",
      st == 404 and len(CALLS) == n_calls, r)
st, r = req("GET", "/api/read/sources", person="bert")
check("app: bert ohne Hilfe und Wiki: leere Liste mit Satz", r["sources"] == [] and "Verwaltung" in r["error"], r)

_pg = open(os.path.join(HERE, "page.html"), encoding="utf-8").read()
check("page: Knopf „Hilfe & Wiki“, Sicht #lesen, „Dazu fragen“",
      'id="readbtn"' in _pg and 'read: "#lesen"' in _pg and 'id="rask"' in _pg, None)
check("page: Wiki-HTML nur vom Server, sonst Markdown über ChatMarkdown",
      'R.doc.format === "html" ? R.doc.text : window.ChatMarkdown.render(md)' in _pg
      and 'querySelectorAll("p > br, li > br")' in _pg and 'R.notice' in _pg, None)
check("Dockerfile nennt reader.py", "reader.py" in open(os.path.join(HERE, "Dockerfile"), encoding="utf-8").read())

srv.shutdown()
fake.shutdown()
shutil.rmtree(DATA, ignore_errors=True)
print(f"\n{sum(RESULTS)} passed, {len(RESULTS) - sum(RESULTS)} failed")
sys.exit(0 if all(RESULTS) else 1)
