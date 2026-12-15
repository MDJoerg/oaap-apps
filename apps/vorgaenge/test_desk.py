"""0.24.0 (RFC-0138): der Schreibtisch im Chat -- Zahlen, Listen, Karte, Aktionen, my_desk.

    py -3 apps/vorgaenge/test_desk.py

Geprüft vor allem: jede Zahl und jede Aktion folgt denselben Regeln wie die Seiten
(„zwei Wege, eine Regel“) -- die Karte bietet genau, was case_post annähme.
"""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
DATA = tempfile.mkdtemp(prefix="vorgaenge-desk-")
os.environ["VORGAENGE_DATA_DIR"] = DATA
os.environ.pop("VORGAENGE_DESK_STALE_DAYS", None)

import app  # noqa: E402
import store  # noqa: E402

fails = 0
checks = 0


def ok(label, cond, detail=""):
    global fails, checks
    checks += 1
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}")
    if not cond and detail:
        print(f"      {str(detail)[:500]}")


GRANTS = {}


class FakeAuthz:
    url = "http://fake"

    def grants(self, uid):
        return GRANTS.get(uid, [])


app.STORE = store.Store(os.path.join(DATA, "t.db"))
app.AUTHZ = FakeAuthz()
srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"
HOST = BASE.split("//")[1]
S = app.STORE
S.add_queue("service", "Service")
S.add_queue("lager", "Lager")

# wie das Gateway die Herkunft setzt (der Chat auf dem Ursprung der Plattform)
SOURCE = {"X-OAAP-Source-Instance": "chat-test", "X-OAAP-Source-App": "chat",
          "X-OAAP-Source-Version": "0.17.0", "X-OAAP-Source-Tenant": "t"}


def person(uid, roles="user"):
    return {"X-OAAP-User-Id": uid, "X-OAAP-Roles": roles, "X-OAAP-Display-Name": uid.title(),
            "X-OAAP-User": "vb." + uid}


def call(method, path, who, body=None, ctype="application/json", origin=BASE, source=True):
    uid, roles = who if isinstance(who, tuple) else (who, "user")
    h = person(uid, roles)
    if source:
        h.update(SOURCE)
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        h["Content-Type"] = ctype
    if method == "POST" and origin:
        h.update({"Origin": origin, "Host": HOST})
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            b = r.read().decode()
            return r.status, (json.loads(b) if b.startswith("{") else b)
    except urllib.error.HTTPError as e:
        b = e.read().decode()
        return e.code, (json.loads(b) if b.startswith("{") else b)


def desk(who, q=""):
    st, d = call("GET", "/platform/cases/desk" + q, who)
    tiles = {t["tile"]: t["n"] for t in d.get("tiles", [])} if isinstance(d, dict) else {}
    return st, d, tiles


def listed(who, q):
    st, d = call("GET", "/platform/cases/desk/list" + q, who)
    return st, [x["number"] for x in (d.get("cases") or [])] if isinstance(d, dict) else []


def card(who, number):
    return call("GET", f"/platform/cases/desk/{number}", who)


def act(who, number, action, body, **kw):
    return call("POST", f"/platform/cases/desk/{number}/{action}", who, body, **kw)


def age(number, days, created=True):
    """Den Vorgang altern lassen -- wie die Uhr es täte."""
    t = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400))
    with S.lock, S.db:
        S.db.execute("UPDATE cases SET updated=?" + (", created=?" if created else "") + " WHERE number=?",
                     (t, t, number) if created else (t, number))


MEL, BEA, CHEF, UTE, SPEZ, OTTO = "mel", "bea", ("chef", "user,tenant_admin"), "ute", "spez", "otto"
for uid in ("mel", "bea", "chef", "ute", "spez", "otto"):
    S.see_person(uid, uid.title(), "vb." + uid)
S.set_member("service", "bea", "handler", "chef")

# --- Tür
st, d = call("GET", "/platform/cases/desk", MEL, source=False)
ok("ohne Herkunft vom Gateway: 404 (wie /platform/feedback)", st == 404, (st, d))

# --- 1. die Meldende
c1 = S.create(kind="bug", title="Drucker druckt nicht", body="", reporter="mel", reporter_name="Mel",
              queue="service")["number"]
c2 = S.create(kind="idea", title="Neues Regal", body="", reporter="mel", reporter_name="Mel",
              queue="lager")["number"]
S.set_status(S.get(c1), "bea", "Bea", "waiting_reporter", "Welches Modell?")
st, d, t = desk(MEL)
ok("Meldende: 200, works false, kein Bereich", st == 200 and d["ok"] and d["works"] is False
   and d["by_queue"] == [] and d["may_all"] is False, d)
ok("Meldende: eigener Vorgang mit Rückfrage zählt in „reported“, sonst nichts",
   t.get("reported") == 1 and sum(t.values()) == 1, t)
ok("Kacheln: alle sechs, in fester Reihenfolge, mit Bezeichnung",
   [x["tile"] for x in d["tiles"]] == list(app.desk.TILES)
   and all(x["label"] == app.desk.TILE_LABEL[x["tile"]] for x in d["tiles"]), d["tiles"])
ok("stale_days ohne Einstellung: 5", d["stale_days"] == 5, d)
st, n = listed(MEL, "?tile=reported")
ok("Meldende: Liste der Kachel reported = c1", st == 200 and n == [c1], n)
st, d = call("GET", "/platform/cases/desk/list?tile=erfunden", MEL)
ok("unbekannte Kachel: 400", st == 400, (st, d))

# --- 2. Zuständige
st, d, t = desk(BEA)
ok("Bea (Zuständige service): works true, may_all false", d["works"] is True and d["may_all"] is False, d)
ok("Bea: c1 neu heute und diese Woche; c2 (lager) zählt nicht",
   t["new_today"] == 1 and t["new_week"] == 1 and t["reported"] == 0, t)
ok("Bea: by_queue nur service mit Titel", d["by_queue"] == [{"queue": "service", "title": "Service", "n": 1}],
   d["by_queue"])
ok("Bea: by_kind bug / Fehler", d["by_kind"] == [{"kind": "bug", "label": "Fehler", "n": 1}], d["by_kind"])
st, n = listed(BEA, "?tile=new_today")
ok("Bea: Liste new_today = c1", n == [c1], n)
st, n = listed(BEA, "?queue=service")
ok("Bea: Liste queue=service = c1", n == [c1], n)
st, n = listed(BEA, "?kind=bug")
ok("Bea: Liste kind=bug = c1", n == [c1], n)
st, n = listed(BEA, "?queue=lager")
ok("KÖDER: Bea: Liste queue=lager leer", st == 200 and n == [], n)
st, d, t2 = desk(BEA, "?all=1")
ok("KÖDER: Bea mit all=1 (kein tenant_admin): eigene Bereiche, all false, may_all false",
   d["all"] is False and d["may_all"] is False and t2 == t, d)
st, d, t = desk(UTE, "?all=1")
ok("KÖDER: Ute (ohne Bereich) mit all=1: works false, nichts gezählt",
   d["works"] is False and d["all"] is False and sum(t.values()) == 0, d)
st, d, t = desk(CHEF)
ok("Chef (tenant_admin) ohne all: works, may_all, aber keine eigenen Bereiche -> 0 neu",
   d["works"] and d["may_all"] and not d["all"] and t["new_today"] == 0, d)
st, d, t = desk(CHEF, "?all=1")
ok("Chef mit all=1: c1 und c2 neu heute, nach Bereich service+lager",
   d["all"] is True and t["new_today"] == 2
   and {x["queue"] for x in d["by_queue"]} == {"service", "lager"}, d)

# --- 3. zugeordnet + ohne Bewegung
c3 = S.create(kind="question", title="Alte Frage", body="", reporter="otto", reporter_name="Otto",
              queue="service")["number"]
S.set_role(S.get(c3), "responsible", "bea", "chef", "Chef")
age(c3, 6)
st, d, t = desk(BEA)
ok("Bea: c3 zugeordnet und ohne Bewegung (6 Tage), neu diese Woche, nicht heute",
   t["assigned"] == 1 and t["stale"] == 1 and t["new_week"] == 2 and t["new_today"] == 1, t)
st, n = listed(BEA, "?tile=stale")
ok("Bea: Liste stale = c3", n == [c3], n)
for env, want, stale in (("10", 10, 0), ("0", 1, 1), ("999", 60, 0), ("abc", 5, 1), ("6", 6, 1)):
    os.environ["VORGAENGE_DESK_STALE_DAYS"] = env
    st, d, t = desk(BEA)
    ok(f"VORGAENGE_DESK_STALE_DAYS={env}: stale_days {want}, stale {stale}",
       d["stale_days"] == want and t["stale"] == stale, (d["stale_days"], t))
os.environ.pop("VORGAENGE_DESK_STALE_DAYS", None)
age(c3, 8)
st, d, t = desk(BEA)
ok("c3 acht Tage alt: nicht mehr neu diese Woche, weiter stale", t["new_week"] == 1 and t["stale"] == 1, t)

# --- 4. Plan eines Spezialisten zur Entscheidung
c4 = S.create(kind="bug", title="Bericht bricht ab", body="", reporter="otto", reporter_name="Otto",
              queue="service")["number"]
S.set_role(S.get(c4), "responsible", "spez", "chef", "Chef")
S.spec_entry(S.get(c4), "spez", "Spez", "plan", "Kurzdump lesen", {"tool": "read_dump", "arguments": {"id": 7}})
plan = [e for e in S.get(c4)["entries"] if e["type"] == "spec"][-1]
ok("Plan angelegt, Vorgang wartet auf Freigabe", S.get(c4)["status"] == "waiting_approval", S.get(c4)["status"])
st, d, t = desk(BEA)
ok("Bea: decide 1", t["decide"] == 1, t)
st, n = listed(BEA, "?tile=decide")
ok("Bea: Liste decide = c4", n == [c4], n)
st, d, t = desk(SPEZ)
ok("KÖDER: der Spezialist entscheidet nicht über seinen eigenen Plan (decide 0)", t["decide"] == 0, t)
st, d = card(BEA, c4)
plans = ((d.get("case") or {}).get("actions") or {}).get("freigabe", {}).get("plans", [])
ok("Karte: freigabe.plans nennt den Plan mit seq, Werkzeug, Argumenten",
   st == 200 and len(plans) == 1 and plans[0]["seq"] == plan["seq"] and plans[0]["kind"] == "plan"
   and plans[0]["tool"] == "read_dump" and plans[0]["arguments"] == {"id": 7}, d)
st, d = card(OTTO, c4)
ok("KÖDER: der Meldende sieht keine Freigabe und keinen internen Eintrag",
   st == 200 and "freigabe" not in d["case"]["actions"]
   and not any(e["internal"] for e in d["case"]["entries"]), d)
st, d = act(BEA, c4, "freigabe", {"seq": plan["seq"], "ok": True})
ok("POST freigabe: 200 mit Karte", st == 200 and d["ok"] and d["case"]["number"] == c4
   and "freigabe" not in d["case"]["actions"], (st, d))
ok("Freigabe gespeichert (ok, unterschrieben), Status in Arbeit",
   any(e["type"] == "approval" and e["data"]["ok"] and e["data"].get("token") for e in S.get(c4)["entries"])
   and S.get(c4)["status"] == "in_progress", S.get(c4)["status"])
st, d, t = desk(BEA)
ok("danach decide 0", t["decide"] == 0, t)
st, d = act(BEA, c4, "freigabe", {"seq": plan["seq"], "ok": True})
ok("zweite Freigabe: 409", st == 409, (st, d))

# --- 5. Karte = was case_post annimmt
st, d = card(MEL, c1)
a = d["case"]["actions"]
ok("Meldende: comment ohne intern, kein status, kein take, keine freigabe",
   a.get("comment") == {"internal": False} and "status" not in a and "take" not in a and "freigabe" not in a, a)
st, d = card(BEA, c1)
a = d["case"]["actions"]
want = app.next_statuses(app.Who("bea", "Bea", {"user"}, [], {"service": "handler"}), S.get(c1))
ok("Bea: comment intern, take, status.to = next_statuses",
   a.get("comment") == {"internal": True} and "take" in a
   and [x["status"] for x in a["status"]["to"]] == want, a)
ok("Bea: status mit Bezeichnung", all(x["label"] == store.STATUS_LABEL.get(x["status"], x["status"])
                                      for x in a["status"]["to"]), a)
st, d = act(BEA, c1, "status", {"status": "closed"})
ok("POST status, der nicht in next_statuses steht: 409", st == 409 and "closed" not in want, (st, d))
st, d = act(BEA, c1, "status", {"status": "in_progress", "text": "Antwort kam per Telefon."})
ok("POST status in_progress: 200, Status gesetzt", st == 200 and S.get(c1)["status"] == "in_progress", (st, d))
st, d = act(BEA, c1, "comment", {"text": "Treiber prüfen.", "internal": True})
ok("POST comment intern (Bea): 200, Eintrag intern",
   st == 200 and any(e["text"] == "Treiber prüfen." and e["internal"] for e in S.get(c1)["entries"]), (st, d))
st, d = act(MEL, c1, "comment", {"text": "heimlich", "internal": True})
ok("KÖDER: POST comment intern (Meldende): 409", st == 409, (st, d))
st, d = act(MEL, c1, "comment", {"text": "HP 4200."})
ok("POST comment (Meldende): 200, öffentlich",
   st == 200 and any(e["text"] == "HP 4200." and not e["internal"] for e in S.get(c1)["entries"]), (st, d))
st, d = act(MEL, c1, "status", {"status": "in_progress"})
ok("KÖDER: POST status (Meldende): 409", st == 409, (st, d))
st, d = act(MEL, c1, "rolle", {})
ok("KÖDER: POST rolle (Meldende): 409", st == 409, (st, d))
st, d = act(BEA, c1, "rolle", {})
ok("POST rolle (Bea übernimmt): 200, verantwortlich, take verschwindet",
   st == 200 and S.get(c1)["responsible"] == "bea" and "take" not in d["case"]["actions"], (st, d))
st, d = act(BEA, c1, "comment", {"text": "x"}, origin="http://evil.example")
ok("POST von fremdem Origin: 403", st == 403, (st, d))
st, d = act(BEA, c1, "comment", {"text": "x"}, origin="")
ok("POST ohne Origin: 403", st == 403, (st, d))
st, d = act(BEA, c1, "comment", b"text=x", ctype="text/plain")
ok("POST text/plain: 415", st == 415, (st, d))
st, d = act(BEA, c1, "move", {"queue": "lager"})
ok("unbekannte Aktion (move): 404", st == 404 and S.get(c1)["queue"] == "service", (st, d))
st, d = act(BEA, c1, "comment", [1, 2])
ok("JSON, aber kein Objekt: 409", st == 409, (st, d))
c5 = S.create(kind="bug", title="Fremd", body="", reporter="otto", reporter_name="Otto",
              queue="lager")["number"]
st, d = card(MEL, c5)
ok("KÖDER: Karte eines Vorgangs, den die Person nicht sieht: 404", st == 404, (st, d))
st, d = act(MEL, c5, "comment", {"text": "x"})
ok("KÖDER: POST auf einen Vorgang, den die Person nicht sieht: 404",
   st == 404 and not any(e["text"] == "x" for e in S.get(c5)["entries"]), (st, d))
st, d = card(MEL, "V-999999")
ok("unbekannte Nummer: 404", st == 404, (st, d))
st, d = act(BEA, c2, "comment", {"text": "x"})
ok("KÖDER: Bea auf c2 (lager): 404", st == 404, (st, d))

# --- 6. MCP my_desk


def rpc(uid, method, params=None, roles="user"):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode()
    h = dict(person(uid, roles), **{"Content-Type": "application/json"})
    req = urllib.request.Request(BASE + "/mcp", data=body, method="POST", headers=h)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def tool(uid, name, args=None, roles="user"):
    res = rpc(uid, "tools/call", {"name": name, "arguments": args or {}}, roles).get("result") or {}
    text = (res.get("content") or [{}])[0].get("text", "")
    try:
        return res.get("isError"), json.loads(text)
    except ValueError:
        return res.get("isError"), text


tl = {t["name"]: t for t in rpc("bea", "tools/list")["result"]["tools"]}
ok("tools/list nennt my_desk, lesend, mit all_areas",
   "my_desk" in tl and tl["my_desk"]["annotations"]["readOnlyHint"]
   and "all_areas" in tl["my_desk"]["inputSchema"]["properties"], tl.get("my_desk"))
err, r = tool("bea", "my_desk")
st, d, t = desk(BEA)
ok("my_desk (Bea): kacheln/nach_bereich/nach_art, dieselben Zahlen wie der Schreibtisch",
   not err and r["kacheln"] == {app.desk.TILE_LABEL[k]: v for k, v in t.items()}
   and r["nach_bereich"] == {x["title"]: x["n"] for x in d["by_queue"]}
   and r["nach_art"] == {x["label"]: x["n"] for x in d["by_kind"]} and r["alle_bereiche"] is False, (r, d))
ok("my_desk (Bea): nach_bereich nur Service", not err and set(r["nach_bereich"]) == {"Service"}, r)
err, r = tool("bea", "my_desk", {"all_areas": True})
ok("KÖDER: my_desk all_areas für Bea: alle_bereiche false", not err and r["alle_bereiche"] is False
   and set(r["nach_bereich"]) == {"Service"}, r)
err, r = tool("chef", "my_desk", {"all_areas": True}, roles="user,tenant_admin")
ok("my_desk all_areas für den tenant_admin: alle Bereiche",
   not err and r["alle_bereiche"] is True and {"Service", "Lager"} <= set(r["nach_bereich"]), r)

# --- 7. 0.32.0 (V31): open in my area, nobody assigned -- old cases nobody took
# showed 0 in every tile (vuebung: 9 such cases in „analyse“, all older than a week)
S.add_queue("halle", "Halle")
S.set_member("halle", "ute", "handler", "chef")
h1 = S.create(kind="bug", title="Alt, niemand", body="", reporter="otto", reporter_name="Otto",
              queue="halle")["number"]
h2 = S.create(kind="idea", title="Alt, niemand 2", body="", reporter="otto", reporter_name="Otto",
              queue="halle")["number"]
h3 = S.create(kind="bug", title="Alt, zugewiesen", body="", reporter="otto", reporter_name="Otto",
              queue="halle")["number"]
S.set_role(S.get(h3), "assignee", "bea", "chef", "Chef")
h4 = S.create(kind="bug", title="Alt, verantwortlich", body="", reporter="otto", reporter_name="Otto",
              queue="halle")["number"]
S.set_role(S.get(h4), "responsible", "ute", "chef", "Chef")
h5 = S.create(kind="bug", title="Erledigt", body="", reporter="otto", reporter_name="Otto",
              queue="halle")["number"]
S.set_status(S.get(h5), "chef", "Chef", "rejected", "doppelt")
for n in (h1, h2, h3, h4, h5):
    age(n, 20)
st, d, t = desk(UTE)
ok("V31: Ute (halle): zwei offene ohne Zuordnung; neu heute/diese Woche 0 wie bisher",
   t["unassigned"] == 2 and t["new_week"] == 0 and t["new_today"] == 0, t)
ok("V31: die bisherigen Kacheln bleiben, die neue steht hinter „Mir zugeordnet“",
   [x["tile"] for x in d["tiles"]][:3] == ["decide", "assigned", "unassigned"]
   and {"new_today", "new_week", "stale", "reported"} <= {x["tile"] for x in d["tiles"]}
   and app.desk.TILE_LABEL["unassigned"] == "Offen im Bereich, niemandem zugeordnet", d["tiles"])
st, n = listed(UTE, "?tile=unassigned")
ok("V31: Liste der Kachel = h1, h2", sorted(n) == sorted([h1, h2]), n)
st, n = listed(BEA, "?tile=unassigned")
ok("KÖDER V31: Bea (nicht in halle) zählt halle nicht mit", st == 200 and h1 not in n and h2 not in n, n)

# --- 8. 0.32.0 (V32): the member roles are explained on the page of an area
st, b = call("GET", "/bereich/halle", CHEF)
ok("V32: Seite des Bereichs erklärt Bearbeiter/in und Clearing (übergeben an Partner)",
   st == 200 and "<b>Clearing</b> darf dasselbe und zusätzlich" in b and "Partner-Mandanten" in b,
   (st, str(b)[:200]))

srv.shutdown()
print("")
print(f"{checks} Prüfungen")
print("ALLE PASS" if not fails else f"{fails} FAIL")
sys.exit(1 if fails else 0)
