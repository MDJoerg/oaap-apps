"""Die MCP-Tür der Vorgänge (RFC-0073: eine App als MCP-Quelle; 0.4.0).

Ein MCP-Gateway desselben Mandanten erreicht sie über die Tür der Plattform
(Verfahren I oder A); die Plattform setzt die Kopfzeilen der PERSON, und
diese Tür antwortet mit genau den Rechten, die die Seite dieser Person gibt
-- dieselben Funktionen (`can_see`, `can_comment`, `Who.may`), kein zweiter
Regelsatz. Was die Seite nicht zeigt, zeigt die Tür nicht; die technischen
Angaben aus dem Browser zeigt sie gar nicht.

JSON-RPC über Streamable HTTP, nur JSON-Antworten, keine Sitzung.
"""
import json
import os
import re

import prozess
import store as _store     # nur die Wörter der Arten (KIND_LABEL)

MCP_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
MAX_LIST = 50

# 0.5.0 (MCP Apps, RFC-0075): get_case bringt eine Ansicht mit -- eine Karte des
# Vorgangs mit Kommentarfeld. Sie lädt nichts von außen (CSP leer) und setzt
# Daten nur als Text ein. Ein MCP-Gateway hält ihren Inhalt fest.
UI_MIME = "text/html;profile=mcp-app"
CASE_VIEW = "ui://vorgaenge/case"
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "views", "case.html"),
          encoding="utf-8") as _f:
    CASE_VIEW_HTML = _f.read()
# 0.27.0 (RFC-0152 §8): das Formular des Schritts im Chat -- dieselben Felder, dieselbe
# Prüfung wie im Vorgang; die Ansicht schickt es über step_complete ab.
STEP_VIEW = "ui://vorgaenge/step"
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "views", "step.html"),
          encoding="utf-8") as _f:
    STEP_VIEW_HTML = _f.read()
VIEWS = {CASE_VIEW: CASE_VIEW_HTML, STEP_VIEW: STEP_VIEW_HTML}

TOOLS = [
    {"name": "list_cases",
     "description": "Vorgänge, die du sehen darfst: von dir gemeldete und die deiner Bereiche. "
                    "Standard nur offene.",
     "inputSchema": {"type": "object", "properties": {
         "include_closed": {"type": "boolean", "description": "auch erledigte"},
         "scope": {"type": "string", "enum": ["all", "mine", "queues"],
                   "description": "mine = von dir gemeldet, queues = in deinen Bereichen"}}},
     "annotations": {"readOnlyHint": True}},
    # 0.17.0 (RFC-0118 §9): suchen wie die Übersicht -- dieselben Vorgänge, dieselben Rechte
    {"name": "search_cases",
     "description": "Sucht in den Vorgängen, die du sehen darfst, nach Wörtern in Nummer, Betreff, "
                    "Beschreibung und Meldender. Standard nur offene.",
     "inputSchema": {"type": "object", "required": ["query"], "properties": {
         "query": {"type": "string", "maxLength": 200, "description": "Suchwörter; alle müssen vorkommen"},
         "include_closed": {"type": "boolean", "description": "auch erledigte"}}},
     "annotations": {"readOnlyHint": True}},
    {"name": "get_case",
     "description": "Ein Vorgang mit Verlauf (Kommentare, Statuswechsel). Die Nummer steht so, wie "
                    "list_cases sie nennt, z. B. V-2026-0042.",
     "inputSchema": {"type": "object", "required": ["number"],
                     "properties": {"number": {"type": "string"}}},
     "annotations": {"readOnlyHint": True},
     "_meta": {"ui": {"resourceUri": CASE_VIEW}}},
    # 0.24.0 (RFC-0138 §5, Stufe 3): der Schreibtisch -- dieselben Zahlen wie im Chat
    {"name": "my_desk",
     "description": "Was bei dir liegt: zur Entscheidung, dir zugeordnet, neu heute und diese "
                    "Woche, ohne Bewegung, eigene Meldungen mit Rückfrage -- als Zahlen, mit "
                    "Aufteilung nach Bereich und Art. Für „Was liegt heute bei mir?“.",
     "inputSchema": {"type": "object", "properties": {
         "all_areas": {"type": "boolean",
                       "description": "alle Bereiche statt der eigenen (nur Mandanten-Administratoren)"}}},
     "annotations": {"readOnlyHint": True}},
    {"name": "list_queues",
     "description": "Die Bereiche des Mandanten (für create_case).",
     "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"readOnlyHint": True}},
    {"name": "create_case",
     "description": "Einen Vorgang melden. Art: bug (Fehler), question (Frage), idea (Idee), "
                    "change (Änderung), internal. Einen Bereich nur angeben, wenn die Person "
                    "ihn ausdrücklich nennt -- sonst weglassen, dann landet er im Eingang. "
                    "Die vorhandenen Bereiche nennt list_queues.",
     "inputSchema": {"type": "object", "required": ["title"], "properties": {
         "title": {"type": "string", "maxLength": 200, "description": "kurzer Betreff"},
         "body": {"type": "string", "maxLength": 10000,
                  "description": "Beschreibung mit dem, was die Person gesagt hat"},
         "kind": {"type": "string", "enum": ["bug", "question", "idea", "change", "internal"]},
         "queue": {"type": "string",
                   "description": "Kennung aus list_queues; weglassen, wenn die Person keinen nennt"}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": False}},
    {"name": "comment_case",
     "description": "Einen Kommentar an einen Vorgang schreiben. Bearbeitende schreiben ohne "
                    "Angabe intern (die meldende Person sieht ihn nicht); internal=false für eine "
                    "Nachricht an sie.",
     "inputSchema": {"type": "object", "required": ["number", "text"], "properties": {
         "number": {"type": "string"}, "text": {"type": "string", "maxLength": 10000},
         "internal": {"type": "boolean", "description": "nur für Bearbeitende"}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": False}},
    # 0.27.0 (RFC-0152 §8): der Schritt eines Prozesses im Chat
    {"name": "step_form",
     "description": "Der aktuelle Schritt des Prozesses eines Vorgangs mit seinem Formular: Felder "
                    "(Typ, Pflicht, Hilfetext, bisheriger Wert), bei einer Entscheidung Frage und "
                    "Optionen, dazu der Kontext. Nur für die Bearbeitenden. Die Werte erfragst du "
                    "bei der Person -- erfinde keine. Steht der Vorgang an mehreren Schritten "
                    "zugleich (parallele Wege), nennt open_steps sie; step wählt einen.",
     "inputSchema": {"type": "object", "required": ["number"],
                     "properties": {"number": {"type": "string"},
                                    "step": {"type": "string", "description": "Kennung eines offenen Schritts"}}},
     "annotations": {"readOnlyHint": True},
     "_meta": {"ui": {"resourceUri": STEP_VIEW}}},
    {"name": "step_complete",
     "description": "Den aktuellen Schritt erledigen, wie step_form ihn nennt. Bei einer Aufgabe: "
                    "values mit den Feldnamen aus step_form (nur die genannten werden geschrieben); "
                    "complete=false speichert nur. Bei einer Entscheidung der Leitung: option und "
                    "reason (Pflicht, steht im Verlauf). Fehlt ein Pflichtfeld, bleibt das "
                    "Eingetragene gespeichert und die Antwort nennt, was fehlt.",
     "inputSchema": {"type": "object", "required": ["number", "step"], "properties": {
         "number": {"type": "string"},
         "step": {"type": "string", "description": "Kennung des Schritts aus step_form"},
         "values": {"type": "object", "description": "Feldname -> Wert (Text, Zahl, true/false)"},
         "complete": {"type": "boolean", "description": "abschließen (Standard) oder nur speichern"},
         "option": {"type": "string", "description": "bei einer Entscheidung: eine der Optionen"},
         "reason": {"type": "string", "maxLength": 10000, "description": "bei einer Entscheidung"}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": False}},
]

# 0.33.1 (RFC-0154 §2.2, V27): Titel für Werkzeuge und Felder -- die Bestätigungskarte des Chats
# liest daraus ihren Satz („Vorgang melden — als du.“, „Betreff: …“) statt create_case/title.
TITLES = {
    "list_cases": ("Vorgänge auflisten", {"include_closed": "Auch erledigte", "scope": "Auswahl"}),
    "search_cases": ("Vorgänge suchen", {"query": "Suchwörter", "include_closed": "Auch erledigte"}),
    "get_case": ("Vorgang anzeigen", {"number": "Vorgang"}),
    "my_desk": ("Mein Schreibtisch", {"all_areas": "Alle Bereiche"}),
    "list_queues": ("Bereiche auflisten", {}),
    "create_case": ("Vorgang melden", {"title": "Betreff", "body": "Beschreibung", "kind": "Art",
                                       "queue": "Bereich"}),
    "comment_case": ("Vorgang kommentieren", {"number": "Vorgang", "text": "Kommentar",
                                              "internal": "Intern"}),
    "step_form": ("Schritt anzeigen", {"number": "Vorgang", "step": "Schritt"}),
    "step_complete": ("Schritt erledigen", {"number": "Vorgang", "step": "Schritt", "values": "Werte",
                                            "complete": "Abschließen", "option": "Entscheidung",
                                            "reason": "Begründung"}),
}
# 0.34.0 (RFC-0154 Stufe 2): der Satz der Karte für die schreibenden Werkzeuge; der Chat füllt
# ihn nur aus den Argumenten. „Art“ zeigt Wörter statt Kennungen.
CONFIRM = {
    "create_case": "Vorgang „{title}“ melden",
    "comment_case": "Vorgang {number} kommentieren",
    "step_complete": "Einen Schritt in Vorgang {number} erledigen",
}
VALUES = {"create_case": {"kind": dict(_store.KIND_LABEL)}}
for _t in TOOLS:
    _title, _fields = TITLES[_t["name"]]
    _t["title"] = _title
    for _k, _v in _t["inputSchema"].get("properties", {}).items():
        _v["title"] = _fields[_k]
    if _t["name"] in CONFIRM:
        _t["annotations"]["oaap/confirm"] = CONFIRM[_t["name"]]
    if _t["name"] in VALUES:
        _t["annotations"]["oaap/values"] = VALUES[_t["name"]]


class Rules:
    """Was die Seite weiß, gebündelt: Prüfungen, Bezeichnungen, Konstanten."""

    def __init__(self, can_see, can_comment, refused, kinds, kind_label, status_label,
                 default_queue, open_statuses, attest, can_read_internal=lambda who, c: False,
                 my_desk=None, can_do_step=lambda who, c, step=None: False, can_lead=lambda who, c: False):
        self.can_see, self.can_comment, self.refused = can_see, can_comment, refused
        self.can_read_internal = can_read_internal
        self.kinds, self.kind_label, self.status_label = kinds, kind_label, status_label
        self.default_queue, self.open = default_queue, open_statuses
        self.attest = attest
        self.my_desk = my_desk
        self.can_do_step, self.can_lead = can_do_step, can_lead


def case_number(raw):
    """Die Nummer, wie der Store sie kennt (V-JJJJ-NNNN). Ein Modell lässt das V- gern weg
    (gemessen 2026-11-08 im Chat: „2026-0001“ statt „V-2026-0001“) -- das ist dieselbe Nummer."""
    n = str(raw or "").strip().upper()
    if re.fullmatch(r"\d{4}-\d{1,6}", n):
        n = "V-" + n
    return n


def _short(c, qt, rules):
    return {"number": c["number"], "title": c["title"], "kind": rules.kind_label.get(c["kind"], c["kind"]),
            "status": rules.status_label.get(c["status"], c["status"]),
            "queue": qt.get(c["queue"], c["queue"]), "reported_by": c["reporter_name"],
            "updated": c["updated"][:16].replace("T", " ")}


def _shown(fd, ctx):
    """Ein Wert, wie ihn die Person versteht: ja/nein statt X/leer, None = noch offen."""
    if fd["name"] not in ctx:
        return None
    v = ctx[fd["name"]]
    if fd["type"] == "yesno":
        return v == "X"
    return v if v != "" else None


def step_state(store, who, rules, c, step=None):
    """Was step_form zeigt -- dieselben Angaben wie die Karte im Vorgang (app.process_card).
    0.30.0 (Stufe 4): bei mehreren offenen Schritten der genannte, sonst der erste."""
    st = (c.get("tech") or {}).get("process")
    if not st:
        raise rules.refused("Dieser Vorgang folgt keinem Prozess.")
    pv = store.process(st.get("key", ""), st.get("version") or 0)
    if not pv:
        raise rules.refused("Die Version des Prozesses fehlt in der Ablage.")
    m, ctx = pv["model"], c["tech"].get("context") or {}
    act = prozess.active_of(dict(st))
    sid = step if step in act else st.get("at")
    s = m["steps"].get(sid) or {}
    a = act.get(sid) or {}
    done = [prozess.step_label(m, e["data"].get("step")) for e in c["entries"]
            if e["type"] == "step" and e["data"].get("event") == "completed"]
    out = {"number": c["number"], "title": c["title"],
           "process": {"key": st["key"], "name": st.get("name") or pv["name"], "version": st["version"]},
           "done_steps": done,
           "context": {fd["label"]: _shown(fd, ctx) for fd in m["fields"]}}
    if st.get("done"):
        out["ended"] = {"at": st["done"][:16].replace("T", " "), "end": s.get("name", "")}
        return out
    out["step"] = {"id": s.get("id"), "name": s.get("name"), "kind": s.get("kind"),
                   "since": (a.get("since") or st.get("since") or "")[:16].replace("T", " ")}
    if len(act) > 1:
        out["open_steps"] = [{"id": x, "name": prozess.step_label(m, x), "kind": m["steps"][x]["kind"]}
                             for x in act if x in m["steps"]]
    if s.get("kind") == "wait":
        out["step"]["until"] = (a.get("until") or "")[:16].replace("T", " ")
        out["may_act"] = False
        out["note"] = "Hier wartet der Prozess, bis die Zeit um ist."
    # 0.31.0 (Stufe 5): ein Aufruf wartet auf seinen Kind-Vorgang, ein Dienst auf den Takt
    if s.get("kind") == "call":
        k = next((x for x in c.get("children") or () if x["id"] == a.get("child")), None)
        out["step"]["child"] = {"number": k["number"], "status": k["status"]} if k else None
        out["may_act"] = False
        out["note"] = "Hier wartet der Prozess auf den Kind-Vorgang; sein Ergebnis kommt von selbst zurück."
    if s.get("kind") == "service":
        sv = a.get("service") or {}
        out["step"]["service"] = {"destination": s.get("destination", ""), "path": s.get("path", ""),
                                  "tries": sv.get("tries", 0), "failed": bool(sv.get("failed")),
                                  "error": sv.get("error", "")}
        out["may_act"] = False
        out["note"] = ("Hier ruft der Prozess einen Dienst. Ist er gescheitert, entscheidet die Leitung auf der "
                       "Seite des Vorgangs: erneut versuchen oder ohne den Dienst weiter.")
    if s.get("kind") == "task":
        out["step"]["role"] = s.get("role") or ""
        if s.get("prompt"):
            out["step"]["prompt"] = s["prompt"]
        if s.get("deadline"):
            out["step"]["deadline"] = s["deadline"]
        if a.get("due"):
            out["step"]["due"] = a["due"][:16].replace("T", " ")
            if a.get("overdue"):
                out["step"]["overdue"] = True
        assign = a.get("assign") or ({} if "active" in st else st.get("assign")) or {}
        if assign:
            # 0.28.0 (RFC-0152 Stufe 2): wie sich die Rolle nach Einheit aufgelöst hat
            out["step"]["assignment"] = assign.get("path", "")
        out["may_act"] = bool(rules.can_do_step(who, c, sid))
        codes = sorted(store.org.codes() or ()) if getattr(store, "org", None) else []
        out["fields"] = []
        for n in s["writes"]:
            fd = prozess.field(m, n)
            f = {"name": n, "label": fd["label"], "type": fd["type"], "required": n in s["requires"],
                 "value": _shown(fd, ctx)}
            for k in ("description", "choices", "max"):
                if fd.get(k):
                    f[k] = fd[k]
            if fd["type"] == "unit" and codes:
                f["choices"] = codes
            out["fields"].append(f)
        if not out["may_act"]:
            out["note"] = ("Diesen Schritt erledigen die Halter der Rolle und wer zugewiesen ist."
                           if assign.get("via") == "unit" else
                           "Diesen Schritt erledigen die Bearbeitenden des Bereichs und wer zugewiesen ist.")
    elif s.get("kind") == "decision":
        out["step"]["question"] = s.get("question") or s.get("name")
        out["options"] = prozess.options(m, s["id"])
        out["may_act"] = bool(rules.can_lead(who, c))
        if not out["may_act"]:
            out["note"] = ("Hier entscheidet die Leitung des Vorgangs: die verantwortliche Person, "
                           "sonst die Bearbeitenden des Bereichs.")
    return out


def _step_complete(store, who, rules, c, args):
    s_id = str(args.get("step") or "")
    st = (c.get("tech") or {}).get("process") or {}
    pv = store.process(st.get("key", ""), st.get("version") or 0) if st else None
    steps = (pv or {}).get("model", {}).get("steps", {}) or {}
    # Vorprüfung 15.12.: ohne step hieß es „Der Vorgang ist inzwischen weiter“
    if not s_id:
        raise rules.refused("step fehlt: die Kennung des Schritts nennt step_form "
                            "(bei parallelen Wegen open_steps).")
    if pv and s_id not in steps:
        raise rules.refused(f"Einen Schritt „{s_id}“ gibt es in diesem Prozess nicht; "
                            "die Kennung nennt step_form.")
    kind = (steps.get(s_id) or {}).get("kind")
    if kind == "decision":
        if not rules.can_lead(who, c):
            raise rules.refused("Hier entscheidet die Leitung des Vorgangs.")
        store.step_decide(c, s_id, str(args.get("option") or ""), str(args.get("reason") or ""),
                          who.id, who.name)
    else:
        # eine Aufgabe -- oder ein Schritt, den es nicht (mehr) gibt: das sagt der Store
        if not rules.can_do_step(who, c, s_id):
            raise rules.refused("Diesen Schritt erledigen die Bearbeitenden des Bereichs und wer zugewiesen ist.")
        values = args.get("values") if isinstance(args.get("values"), dict) else {}
        store.step_save(c, s_id, values, who.id, who.name,
                        complete=args.get("complete") is not False, partial=True)
    return dict(step_state(store, who, rules, store.get(c["number"])), done=True)


def _tool(store, who, rules, name, args):
    queues = store.queues()
    qt = {q["id"]: q["title"] for q in queues}
    if name == "list_queues":
        return [{"id": q["id"], "title": q["title"]} for q in queues]
    if name == "my_desk":
        if rules.my_desk is None:
            raise rules.refused("Der Schreibtisch ist hier nicht eingerichtet.")
        return rules.my_desk(store, who, bool(args.get("all_areas")))
    if name == "search_cases":
        words = str(args.get("query") or "").lower().split()[:20]
        if not words:
            raise rules.refused("Bitte mindestens ein Suchwort angeben.")
        open_only = not args.get("include_closed")
        readable = who.readable(queues)
        rows = (store.listing(queues=readable, open_only=open_only) if readable else [])             + store.listing(reporter=who.id, open_only=open_only)             + store.listing(person=who.id, open_only=open_only)             + store.listing(involved=who.id, open_only=open_only)
        seen, out = set(), []
        for c in rows:
            if c["number"] in seen or not rules.can_see(who, c):
                continue
            hay = " ".join(str(c.get(k) or "") for k in ("number", "title", "body", "reporter_name")).lower()
            if all(w in hay for w in words):
                seen.add(c["number"])
                out.append(_short(c, qt, rules))
        out.sort(key=lambda x: x["updated"], reverse=True)
        return {"count": len(out), "cases": out[:MAX_LIST]}
    if name == "list_cases":
        scope = args.get("scope") or "all"
        open_only = not args.get("include_closed")
        readable = who.readable(queues)
        rows = []
        if scope in ("all", "queues") and readable:
            rows += store.listing(queues=readable, open_only=open_only)
        if scope in ("all", "mine"):
            rows += store.listing(reporter=who.id, open_only=open_only)
        if scope == "all":
            rows += store.listing(person=who.id, open_only=open_only)
        seen, out = set(), []
        for c in rows:
            if c["number"] not in seen and rules.can_see(who, c):
                seen.add(c["number"])
                out.append(_short(c, qt, rules))
        out.sort(key=lambda x: x["updated"], reverse=True)
        return {"count": len(out), "cases": out[:MAX_LIST]}
    if name in ("get_case", "comment_case", "step_form", "step_complete"):
        c = store.get(case_number(args.get("number")))
        if not c or not rules.can_see(who, c):
            raise rules.refused("Diesen Vorgang gibt es nicht, oder er liegt nicht in einem "
                                "deiner Bereiche.")
        if name in ("step_form", "step_complete"):
            # der Prozess ist intern: die meldende Person als solche sieht ihn nicht (wie die Seite)
            if not rules.can_read_internal(who, c):
                raise rules.refused("Den Prozess eines Vorgangs sehen nur die Bearbeitenden.")
            if name == "step_form":
                return step_state(store, who, rules, c, str(args.get("step") or "") or None)
            return _step_complete(store, who, rules, c, args)
        if name == "comment_case":
            if not rules.can_comment(who, c):
                raise rules.refused("Kommentieren dürfen hier nur die Meldende und der Bereich.")
            handler = rules.can_read_internal(who, c)
            internal = args.get("internal")
            internal = handler if internal is None else bool(internal)
            if internal and not handler:
                raise rules.refused("Intern kommentieren können nur die Bearbeitenden.")
            store.comment(c, who.id, who.name, args.get("text"), internal)
            return {"number": c["number"], "commented": True, "internal": internal}
        out = _short(c, qt, rules)
        out["description"] = c["body"]
        # Der Verlauf, wie die Seite ihn dieser Person zeigt: interne Einträge nur für die
        # Bearbeitenden (0.10.0, RFC-0103 D5, Köder 4)
        internal = rules.can_read_internal(who, c)
        out["history"] = [dict({"at": e["at"][:16].replace("T", " "), "by": e["actor_name"],
                                "type": e["type"], "text": e["text"]},
                               **({"internal": True} if e.get("internal") else {}))
                          for e in c["entries"] if internal or not e.get("internal")]
        st = (c.get("tech") or {}).get("process")
        if st and internal:
            # 0.27.0: dass ein Prozess läuft, und wo -- das Formular liefert step_form
            pv = store.process(st.get("key", ""), st.get("version") or 0)
            out["process"] = {"name": st.get("name") or "", "version": st.get("version"),
                              "ended": bool(st.get("done")),
                              "step": prozess.step_label(pv["model"], st.get("at")) if pv else st.get("at"),
                              "form": "step_form"}
        return out
    if name == "create_case":
        kind = args.get("kind") or "question"
        if kind not in rules.kinds:
            raise rules.refused(f"Art {kind} gibt es nicht: " + ", ".join(rules.kinds) + ".")
        queue = str(args.get("queue") or rules.default_queue)
        if queue not in qt:
            hit = [q for q, t in qt.items() if t.lower() == queue.lower()]
            if not hit:
                raise rules.refused(f"Bereich {queue} gibt es nicht: " + ", ".join(qt) + ".")
            queue = hit[0]
        made = store.create(kind=kind, title=args.get("title"), body=args.get("body") or "",
                            reporter=who.id, reporter_name=who.name, queue=queue,
                            attested=rules.attest(who))
        return {"number": made["number"], "created": True, "queue": qt[queue]}
    raise rules.refused("unbekanntes Werkzeug")


def answer(store, who, rules, msg):
    """Die JSON-RPC-Antwort auf eine Nachricht; None bei einer Benachrichtigung."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not msg.get("method"):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    if "id" not in msg:
        return None
    method, params = msg["method"], msg.get("params") or {}

    def ok(result):
        return {"jsonrpc": "2.0", "id": msg["id"], "result": result}

    def err(code, text):
        return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": code, "message": text}}

    if method == "initialize":
        asked = params.get("protocolVersion")
        return ok({"protocolVersion": asked if asked in MCP_VERSIONS else MCP_VERSIONS[0],
                   "capabilities": {"tools": {}, "resources": {}},
                   "serverInfo": {"name": "vorgaenge", "title": "Vorgänge", "version": rules.attest(who)["version"]}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "resources/list":
        return ok({"resources": [{"uri": CASE_VIEW, "name": "Vorgang als Karte", "mimeType": UI_MIME},
                                 {"uri": STEP_VIEW, "name": "Schritt eines Prozesses als Formular",
                                  "mimeType": UI_MIME}]})
    if method == "resources/templates/list":
        # Gehört zur Fähigkeit `resources`; ohne Antwort hielt ein Gateway den ganzen
        # Katalog für unlesbar (gemessen 2026-11-08 an mcp-gateway 0.8.0).
        return ok({"resourceTemplates": []})
    if method == "resources/read":
        uri = params.get("uri")
        if uri not in VIEWS:
            return err(-32002, "Resource not found")
        return ok({"contents": [{"uri": uri, "mimeType": UI_MIME, "text": VIEWS[uri],
                                 "_meta": {"ui": {"csp": {}, "prefersBorder": True}}}]})
    if method == "tools/call":
        name = params.get("name")
        if name not in {t["name"] for t in TOOLS}:
            return err(-32602, "Unknown tool")
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            text, failed = json.dumps(_tool(store, who, rules, name, args), ensure_ascii=False), False
        except rules.refused as e:
            text, failed = str(e), True
        return ok({"content": [{"type": "text", "text": text}], "isError": failed})
    return err(-32601, "Method not found")
