"""Prozesse im Vorgang (RFC-0152 Stufe 1): ein BPMN-Modell als Leitplanke.

Nur Standardbibliothek, kein Netz, keine Platte. Drei Teile:

1. `parse(data)` liest ein BPMN-2.0-Modell in der OAAP-Teilmenge (§3) und
   gibt zurück, was die Leitplanke braucht -- oder `ModelError` mit jedem
   Grund, das Element jeweils genannt. Geprüft werden die Elemente, die
   `oaap:`-Angaben UND der Graph (Stufe 0, F3: der Modellierer lässt
   Sackgassen und Verzweigungen ohne Gateway zu).
2. `check_values(...)` prüft Feldwerte gegen die Feldliste des Prozesses --
   mit `gates.validate`, derselben Prüfung wie an einem Tor (RFC-0152 D4).
3. `settle(...)` / `after(...)` gehen im Modell weiter: eine Aufgabe wartet
   auf ihre Bearbeitenden, eine Entscheidung mit Regel entscheidet sich
   selbst, eine ohne Regel wartet auf den Leiter, ein Ende beendet.

Was noch nicht läuft, lehnt das Hochladen ab, damit kein Vorgang an einem
Schritt hängen bleibt, den niemand ausführt.

Stufe 4 (0.30.0): parallele Gateways (Teilen und Zusammenführen), Fristen
(`oaap:deadline`, Grenzereignisse mit Zeitgeber, unterbrechend oder nicht),
Warten (Zwischenereignis mit Zeitgeber), die Statusnotiz am Prozess
(`oaap:statusEvery`, `oaap:statusText`) und das Diagramm aus den
BPMN-Angaben (`diagram`, `svg`). Ein Vorgang kann an mehreren Schritten
zugleich stehen: `walk` geht von einer Liste von Wegen aus weiter.

Stufe 5 (0.31.0): der Aufruf (`callActivity`) startet einen Kind-Vorgang und
wartet auf sein Ende (§7); die Service-Aufgabe ruft über eine Destination der
Plattform einen Dienst, z. B. einen Node-RED-Flow (§6.5); ein Start mit
Zeitgeber (`timeCycle`, `timeDate`) oder mit Nachricht (eine Lieferung durch ein
Tor der Plattform, §3).
"""
import html
import re
import xml.etree.ElementTree as ET

import gates

BPMN = "http://www.omg.org/spec/BPMN/20100524/MODEL"
OAAP = "urn:oaap:bpmn:1"
MAX_BYTES = 1024 * 1024
KEY = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
# 0.28.0: der Name einer Rolle, wie ihn die Seite „Rollen“ annimmt (oaap:role im Modell)
ROLE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
TYPES = gates.TYPES + ("person", "unit")
ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,79}$")

# Element -> Art des Schritts. Alles andere unter <process> wird abgelehnt.
SUBSET = {
    "startEvent": "start", "endEvent": "end", "userTask": "task",
    "serviceTask": "service", "exclusiveGateway": "decision",
    "parallelGateway": "parallel", "boundaryEvent": "boundary",
    "callActivity": "call", "intermediateCatchEvent": "wait",
}
# in der Teilmenge, aber erst in einer späteren Stufe ausgeführt (seit 0.31.0: nichts mehr)
LATER = {}
# 0.31.0: der Name einer Destination (wie die Plattform ihn annimmt) und ein Pfad darunter
DEST = re.compile(r"^[a-z0-9][a-z0-9-]{0,38}[a-z0-9]$")
DEST_PATH = re.compile(r"^/[A-Za-z0-9._~/-]{0,199}$")
QUEUE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
# ein Start mit Zeitgeber: höchstens ein Vorgang je Stunde
START_EVERY_MIN = 3600
ISO_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?Z$")
STRUCTURE = {"sequenceFlow", "laneSet", "extensionElements", "documentation"}
EVENT_DEFS = {
    "startEvent": {None, "timerEventDefinition", "messageEventDefinition"},
    "endEvent": {None},
    "boundaryEvent": {"timerEventDefinition"},
    "intermediateCatchEvent": {"timerEventDefinition"},
}
BPMNDI = "http://www.omg.org/spec/BPMN/20100524/DI"
DC = "http://www.omg.org/spec/DD/20100524/DC"
DI = "http://www.omg.org/spec/DD/20100524/DI"
ISO_DURATION = re.compile(r"^P(?!$)(\d+Y)?(\d+M)?(\d+W)?(\d+D)?(T(?=\d)(\d+H)?(\d+M)?(\d+S)?)?$")
RULE_TOKEN = re.compile(
    r'\s*(?:(?P<num>-?\d+(?:\.\d+)?)|(?P<str>"[^"]*")|(?P<op>>=|<=|!=|=|>|<)'
    r'|(?P<word>[a-z][a-z0-9_]*)|(?P<paren>[()]))')
# eine Entscheidung mit Regel: wahr -> ja, falsch -> nein
RULE_OPTIONS = ("ja", "nein")
TEXT_MAX = 2000
KIND_WORD = {"start": "Start", "end": "Ende", "task": "Aufgabe", "decision": "Entscheidung",
             "boundary": "Frist", "service": "Service-Aufgabe", "parallel": "Parallel",
             "call": "Aufruf", "wait": "Warten"}
STATUS_TEXT_MAX = 1000


class ModelError(Exception):
    """Ein Modell außerhalb der Teilmenge; `reasons` nennt jedes Element."""

    def __init__(self, reasons):
        super().__init__("; ".join(reasons))
        self.reasons = list(reasons)


def _local(tag):
    return tag.split("}", 1)[1] if "}" in tag else tag


def _ns(tag):
    return tag[1:].split("}", 1)[0] if tag.startswith("{") else ""


def _oaap(el):
    return {_local(k): v for k, v in el.attrib.items() if _ns(k) == OAAP}


def parse_rule(rule, fields):
    """Vergleiche auf Feldern, verbunden mit and/or; keine Aufrufe, kein Code
    (RFC-0152 §6.2, §11). -> [[feld, op, wert], 'and'|'or', ...]"""
    toks, pos = [], 0
    while pos < len(rule):
        m = RULE_TOKEN.match(rule, pos)
        if not m or m.end() == pos:
            if not rule[pos:].strip():
                break
            raise ValueError(f"Regel: nicht lesbar ab {rule[pos:pos + 20]!r}")
        pos = m.end()
        kind = m.lastgroup
        toks.append((kind, m.group(kind)))
    out, i = [], 0
    while True:
        if i + 3 > len(toks):
            raise ValueError("Regel: Vergleich unvollständig (Feld, Operator, Wert)")
        (k1, f), (k2, op), (k3, v) = toks[i:i + 3]
        if k1 != "word" or f not in fields:
            raise ValueError(f"Regel: {f!r} ist kein Feld des Prozesses")
        if k2 != "op" or k3 not in ("num", "str"):
            raise ValueError("Regel: Feld, Operator, Zahl oder \"Text\"")
        out.append([f, op, v[1:-1] if k3 == "str" else v])
        i += 3
        if i == len(toks):
            return out
        if toks[i] not in (("word", "and"), ("word", "or")):
            raise ValueError(f"Regel: and/or erwartet, nicht {toks[i][1]!r}")
        out.append(toks[i][1])
        i += 1


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _compare(a, op, b):
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None:
        a, b = na, nb
    else:
        a, b = str(a), str(b)
    return {"=": a == b, "!=": a != b, ">": a > b, "<": a < b,
            ">=": a >= b, "<=": a <= b}[op]


def eval_rule(parsed, context):
    """and bindet stärker als or. Ein leeres Feld ist der leere Text."""
    groups, cur = [], []
    for part in parsed:
        if part == "or":
            groups.append(cur)
            cur = []
        elif part != "and":
            f, op, v = part
            cur.append(_compare(context.get(f, ""), op, v))
    groups.append(cur)
    return any(all(g) for g in groups)


def _fields(proc):
    """Die Feldliste als <oaap:field>-Elemente (Stufe 0, F2)."""
    out, errs, seen = [], [], set()
    ext = proc.find(f"{{{BPMN}}}extensionElements")
    for e in (ext.findall(f"{{{OAAP}}}field") if ext is not None else []):
        name = e.get("name") or ""
        if not gates.FIELD_RE.match(name):
            errs.append(f"Feld {name!r}: a-z, 0-9, _ (mit Buchstabe vorn)")
            continue
        if name in seen:
            errs.append(f"Feld {name}: doppelt")
            continue
        seen.add(name)
        typ = e.get("type") or "text"
        if typ not in TYPES:
            errs.append(f"Feld {name}: Typ {typ!r} (erlaubt: {', '.join(TYPES)})")
            continue
        f = {"name": name, "type": typ, "label": (e.get("label") or name)[:80],
             "description": (e.get("description") or "")[:200]}
        if typ in ("text", "person", "unit"):
            try:
                f["max"] = int(e.get("max") or (TEXT_MAX if typ == "text" else 200))
            except ValueError:
                errs.append(f"Feld {name}: max ist eine Zahl")
                continue
            if not 1 <= f["max"] <= gates.TEXT_MAX:
                errs.append(f"Feld {name}: max 1..{gates.TEXT_MAX}")
                continue
        if typ == "choice":
            f["choices"] = (e.get("choices") or "").split()[:30]
            if not f["choices"]:
                errs.append(f"Feld {name}: eine Auswahl braucht choices")
                continue
        out.append(f)
    if len(out) > gates.MAX_FIELDS:
        errs.append(f"höchstens {gates.MAX_FIELDS} Felder")
    return out, errs


def _graph(steps, flows):
    """Was eine Leitplanke verfolgen kann (Stufe 0, F3)."""
    bad, out = [], {}
    for fid, f in flows.items():
        if f["from"] not in steps or f["to"] not in steps:
            bad.append(f"{fid}: Fluss von oder zu einem unbekannten Schritt")
            continue
        out.setdefault(f["from"], []).append(fid)
    for sid, s in steps.items():
        n = len(out.get(sid, []))
        if s["kind"] == "end":
            if n:
                bad.append(f"{sid}: ein Ende hat keinen Ausgang")
        elif n == 0:
            bad.append(f"{sid}: führt nirgendwohin")
        elif s["kind"] == "decision":
            if n < 2:
                bad.append(f"{sid}: eine Entscheidung braucht zwei Ausgänge")
            opts = []
            for fid in out[sid]:
                o = flows[fid].get("option")
                if not o:
                    bad.append(f"{fid}: Ausgang von {sid} ohne oaap:option")
                opts.append(o)
            if len(set(opts)) != len(opts):
                bad.append(f"{sid}: zwei Ausgänge mit derselben Option")
            if s.get("rule") is not None and sorted(o or "" for o in opts) != sorted(RULE_OPTIONS):
                bad.append(f"{sid}: eine Entscheidung mit Regel hat genau die Ausgänge ja und nein")
        elif s["kind"] != "parallel" and n > 1:
            bad.append(f"{sid}: {n} Ausgänge ohne Gateway")
        if s["kind"] == "parallel":
            for fid in out.get(sid, []):
                if flows[fid].get("option"):
                    bad.append(f"{fid}: ein paralleles Gateway hat keine Optionen (alle Wege laufen)")
        if s["kind"] == "boundary" and steps.get(s.get("on"), {}).get("kind") != "task":
            bad.append(f"{sid}: eine Frist hängt an einer Aufgabe")
    for s in steps.values():
        s["out"] = sorted(out.get(s["id"], []))
        s["in"] = sorted(fid for fid, f in flows.items() if f["to"] == s["id"] and f["from"] in steps)
    starts = [sid for sid, s in steps.items() if s["kind"] == "start"]
    seen, todo = set(), list(starts)
    while todo:
        sid = todo.pop()
        if sid in seen or sid not in steps:
            continue
        seen.add(sid)
        todo += [flows[f]["to"] for f in out.get(sid, [])]
        todo += [b for b, s in steps.items() if s["kind"] == "boundary" and s.get("on") == sid]
    for sid in steps:
        if sid not in seen:
            bad.append(f"{sid}: vom Start nicht erreichbar")
    return bad


def parse(data):
    """BPMN-XML (bytes) -> Modell als dict, oder ModelError."""
    if not isinstance(data, (bytes, bytearray)):
        data = str(data).encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ModelError([f"höchstens {MAX_BYTES // 1024} KB"])
    # Stufe 0, F6: keine Entitäten aus hochgeladenen Dateien
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ModelError(["ein Modell mit DOCTYPE wird abgelehnt"])
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise ModelError([f"kein lesbares XML ({e})"])
    if root.tag != f"{{{BPMN}}}definitions":
        raise ModelError(["kein BPMN-2.0-Modell (bpmn:definitions fehlt)"])
    procs = root.findall(f"{{{BPMN}}}process")
    if len(procs) != 1:
        raise ModelError([f"genau ein Prozess, gefunden {len(procs)}"])
    proc = procs[0]
    fields, bad = _fields(proc)
    names = {f["name"] for f in fields}
    steps, flows, lanes, lane_of = {}, {}, {}, {}
    for el in proc:
        if _ns(el.tag) != BPMN:
            bad.append(f"fremdes Element {_local(el.tag)}")
            continue
        t = _local(el.tag)
        eid = el.get("id") or ""
        if t in STRUCTURE:
            if t == "sequenceFlow":
                if not ID.match(eid):
                    bad.append(f"Fluss ohne gültige id ({eid!r})")
                    continue
                if el.find(f"{{{BPMN}}}conditionExpression") is not None:
                    bad.append(f"{eid}: Bedingungsausdruck (stattdessen oaap:rule an der Entscheidung)")
                a = _oaap(el)
                flows[eid] = {"id": eid, "from": el.get("sourceRef"), "to": el.get("targetRef"),
                              "name": el.get("name") or "", "option": a.get("option", "")[:80]}
            elif t == "laneSet":
                for lane in el.iter(f"{{{BPMN}}}lane"):
                    lid = lane.get("id") or ""
                    lanes[lid] = {"id": lid, "name": lane.get("name") or "",
                                  "role": _oaap(lane).get("role", "")}
                    for r in lane.findall(f"{{{BPMN}}}flowNodeRef"):
                        lane_of[(r.text or "").strip()] = lid
            continue
        if t not in SUBSET:
            bad.append(f"{eid or t}: {t} gehört nicht zur Teilmenge")
            continue
        if not ID.match(eid):
            bad.append(f"{t} ohne gültige id ({eid!r})")
            continue
        a = _oaap(el)
        kind = SUBSET[t]
        s = {"id": eid, "kind": kind, "name": (el.get("name") or "").strip()[:120] or eid}
        if kind in LATER:
            bad.append(f"{eid}: {KIND_WORD[kind]} wird erst ab {LATER[kind]} ausgeführt")
        if t in EVENT_DEFS:
            defs = [_local(c.tag) for c in el if _local(c.tag).endswith("EventDefinition")]
            d = defs[0] if defs else None
            if len(defs) > 1 or d not in EVENT_DEFS[t]:
                bad.append(f"{eid}: {t} mit {d}")
            if t == "intermediateCatchEvent" and d != "timerEventDefinition":
                bad.append(f"{eid}: ein Zwischenereignis nur mit Zeitgeber (Warten)")
            if t == "startEvent" and d:
                # Stufe 5: ein Start mit Zeitgeber oder mit Nachricht (Tor)
                s["trigger"] = "timer" if d == "timerEventDefinition" else "message"
                if d == "timerEventDefinition":
                    bad += [f"{eid}: {x}" for x in _start_timer(el, s)]
            elif d == "timerEventDefinition":
                dur = el.find(f".//{{{BPMN}}}timeDuration")
                s["timer"] = (dur.text or "").strip() if dur is not None else ""
                if not ISO_DURATION.match(s["timer"]):
                    bad.append(f"{eid}: Zeitgeber ist keine ISO-Dauer (z. B. P2D)")
            if t == "boundaryEvent":
                s["on"] = el.get("attachedToRef") or ""
                s["interrupting"] = el.get("cancelActivity", "true") == "true"
        if kind == "start":
            s["public"] = a.get("public") == "true"
            if s["public"] and s.get("trigger"):
                bad.append(f"{eid}: ein öffentliches Startformular startet ohne Zeitgeber und Nachricht")
            if s.get("trigger") == "timer":
                # wer einen Vorgang meldet, den niemand gemeldet hat: der Bereich und ein Betreff
                s["queue"] = a.get("queue", "")
                s["title"] = a.get("title", "")[:120]
                if s["queue"] and not QUEUE.match(s["queue"]):
                    bad.append(f"{eid}: oaap:queue {s['queue']!r} ist keine Kennung eines Bereichs")
            # Stufe 3 (§8): die Felder des Startformulars, wie bei einer Aufgabe
            s["writes"] = a.get("writes", "").split()
            s["requires"] = a.get("requires", "").split()
            for k in ("writes", "requires"):
                for n in s[k]:
                    if n not in names:
                        bad.append(f"{eid}: {k} nennt das unbekannte Feld {n!r}")
            for n in s["requires"]:
                if n not in s["writes"]:
                    bad.append(f"{eid}: requires nennt {n!r}, das das Startformular nicht schreibt")
        if kind == "task":
            s["role_own"] = a.get("role", "")[:80]
            s["writes"] = a.get("writes", "").split()
            s["requires"] = a.get("requires", "").split()
            s["unit_field"] = a.get("unitField", "")
            s["prompt"] = a.get("prompt", "")[:2000]
            s["deadline"] = a.get("deadline", "")
            if s["deadline"] and not ISO_DURATION.match(s["deadline"]):
                bad.append(f"{eid}: Frist {s['deadline']!r} ist keine ISO-Dauer (z. B. P2D)")
            for k in ("writes", "requires"):
                for n in s[k]:
                    if n not in names:
                        bad.append(f"{eid}: {k} nennt das unbekannte Feld {n!r}")
            if s["unit_field"] and s["unit_field"] not in names:
                bad.append(f"{eid}: unitField nennt das unbekannte Feld {s['unit_field']!r}")
        if kind == "service":
            # §6.5: über eine Destination der Plattform (die App sieht den Schlüssel nie)
            s["destination"] = a.get("destination", "")
            s["path"] = a.get("path", "") or "/"
            s["reads"] = a.get("reads", "").split()
            s["writes"] = a.get("writes", "").split()
            if not DEST.match(s["destination"]):
                bad.append(f"{eid}: eine Service-Aufgabe braucht oaap:destination (Name einer Destination)")
            if not DEST_PATH.match(s["path"]) or ".." in s["path"]:
                bad.append(f"{eid}: oaap:path {s['path']!r} ist kein Pfad (z. B. /angebot)")
            for k in ("reads", "writes"):
                for n in s[k]:
                    if n not in names:
                        bad.append(f"{eid}: {k} nennt das unbekannte Feld {n!r}")
        if kind == "call":
            # §7: ein Kind-Vorgang in einem Bereich, mit eigenem Prozess oder ohne
            s["process"] = (el.get("calledElement") or a.get("process", "")).strip()
            s["queue"] = a.get("queue", "")
            s["title"] = a.get("title", "")[:120]
            s["passes"] = a.get("passes", "").split()
            s["returns"] = a.get("returns", "").split()
            if s["process"] and not KEY.match(s["process"]):
                bad.append(f"{eid}: calledElement {s['process']!r} ist keine Kennung eines Prozesses")
            if s["queue"] and not QUEUE.match(s["queue"]):
                bad.append(f"{eid}: oaap:queue {s['queue']!r} ist keine Kennung eines Bereichs")
            for k in ("passes", "returns"):
                for n in s[k]:
                    if n not in names:
                        bad.append(f"{eid}: {k} nennt das unbekannte Feld {n!r}")
            if s["returns"] and not s["process"]:
                bad.append(f"{eid}: ein Kind-Vorgang ohne Prozess gibt nur seinen Abschlusstext zurück "
                           "(oaap:returns braucht calledElement)")
        if kind == "decision":
            s["question"] = a.get("question", "")[:300] or s["name"]
            s["rule"] = a.get("rule")
            if s["rule"] is not None:
                try:
                    s["rule_parsed"] = parse_rule(s["rule"], names)
                except ValueError as e:
                    bad.append(f"{eid}: {e}")
        steps[eid] = s
    starts = [sid for sid, s in steps.items() if s["kind"] == "start"]
    if len(starts) != 1:
        bad.append(f"genau ein Start, gefunden {len(starts)}")
    # Stufe 4 (§6.3): die regelmäßige Statusnotiz an die meldende Person
    pa = _oaap(proc)
    status_every = pa.get("statusEvery", "")
    if status_every and not ISO_DURATION.match(status_every):
        bad.append(f"oaap:statusEvery {status_every!r} ist keine ISO-Dauer (z. B. P7D)")
    elif status_every and seconds(status_every) < 3600:
        bad.append("oaap:statusEvery: höchstens eine Notiz je Stunde (mindestens PT1H)")
    bad += _graph(steps, flows)
    # Stufe 0, F5: die Rolle der Aufgabe, sonst die ihrer Bahn
    for sid, s in steps.items():
        s["lane"] = lane_of.get(sid, "")
        if s["kind"] == "task":
            s["role"] = s.pop("role_own") or lanes.get(s["lane"], {}).get("role", "")
    if bad:
        raise ModelError(bad)
    return {"id": proc.get("id") or "", "name": (proc.get("name") or proc.get("id") or "")[:120],
            "fields": fields, "steps": steps, "flows": flows, "lanes": lanes,
            "start": starts[0], "status_every": status_every,
            "status_text": pa.get("statusText", "").strip()[:STATUS_TEXT_MAX],
            "description": _documentation(proc)}


def _documentation(proc):
    """0.33.0 (V23): what the process is for, one or two sentences -- the BPMN element
    `documentation` directly under the process. A card on „Neuer Vorgang“ shows it."""
    d = proc.find(f"{{{BPMN}}}documentation")
    return " ".join((d.text or "").split())[:DESCRIPTION_MAX] if d is not None else ""


DESCRIPTION_MAX = 300


def first_task(model):
    """0.33.0 (V23): the task the start leads to directly, or None. Its fields are asked
    when the case is created in the app."""
    st = model["steps"][model["start"]]
    for fid in st.get("out", ()):
        nxt = model["steps"].get(model["flows"][fid]["to"]) or {}
        if nxt.get("kind") == "task":
            return nxt
    return None


def roles(model):
    """0.33.0 (V23): the roles of the tasks, in model order, each once."""
    out = []
    for s in model["steps"].values():
        if s["kind"] == "task" and s.get("role") and s["role"] not in out:
            out.append(s["role"])
    return out


BAR_KINDS = ("task", "decision", "call", "service", "wait")


def bar(model, done, active, ended):
    """0.33.0 (V23): the step bar -- what is done (each once, in order), what is now,
    and the end. -> [(label, state)] with state done | now | todo. Ahead of the current
    step it names nothing: on a branching process the way ahead is not known yet."""
    out, seen = [], set()
    for sid in done:
        s = model["steps"].get(sid) or {}
        if sid in seen or s.get("kind") not in BAR_KINDS:
            continue
        seen.add(sid)
        out.append((step_label(model, sid), "done"))
    for sid in active:
        if sid not in seen and (model["steps"].get(sid) or {}).get("kind") in BAR_KINDS:
            out.append((step_label(model, sid), "now"))
    out.append(("Fertig", "done" if ended else "todo"))
    return out


def _start_timer(el, s):
    """Stufe 5: `timeCycle` als R/Dauer oder R/Beginn/Dauer (Beginn in UTC, …Z), oder
    `timeDate` einmal. -> Fehler; schreibt s["every"] (Sekunden, 0 = einmal), s["first"]."""
    cyc = el.find(f".//{{{BPMN}}}timeCycle")
    date = el.find(f".//{{{BPMN}}}timeDate")
    s["every"], s["first"] = 0, ""
    if cyc is not None:
        parts = (cyc.text or "").strip().split("/")
        if len(parts) not in (2, 3) or parts[0] != "R":
            return ["timeCycle als R/PT24H oder R/2026-12-15T07:00:00Z/P1D (ohne Zahl der Wiederholungen)"]
        dur = parts[-1]
        if not ISO_DURATION.match(dur):
            return [f"timeCycle: {dur!r} ist keine ISO-Dauer"]
        if len(parts) == 3:
            if not ISO_TIME.match(parts[1]):
                return [f"timeCycle: Beginn {parts[1]!r} als 2026-12-15T07:00:00Z (UTC)"]
            s["first"] = parts[1] if len(parts[1]) == 20 else parts[1][:-1] + ":00Z"
        s["every"] = seconds(dur)
        if s["every"] < START_EVERY_MIN:
            return ["ein Start mit Zeitgeber höchstens einmal je Stunde (mindestens PT1H)"]
        return []
    if date is not None:
        t = (date.text or "").strip()
        if not ISO_TIME.match(t):
            return [f"timeDate {t!r} als 2026-12-15T07:00:00Z (UTC)"]
        s["first"] = t if len(t) == 20 else t[:-1] + ":00Z"
        return []
    return ["ein Start mit Zeitgeber braucht timeCycle oder timeDate"]


def start_trigger(model):
    """Wie der Prozess startet: "" (eine Person, ein Formular), "timer" oder "message"."""
    return model["steps"][model["start"]].get("trigger", "")


def gate_values(model, values):
    """Stufe 5: was eine Lieferung durch ein Tor in den Kontext schreibt -- die Felder,
    die der Start mit Nachricht in oaap:writes nennt (ohne writes: jedes gleichnamige)."""
    s = model["steps"][model["start"]]
    allowed = s.get("writes") or [f["name"] for f in model["fields"]]
    return {k: v for k, v in (values or {}).items() if k in allowed}


def key_from(model):
    """Eine Kennung für den Mandanten aus der id des BPMN-Prozesses."""
    k = re.sub(r"[^a-z0-9-]+", "-", (model.get("id") or "").lower()).strip("-")
    k = re.sub(r"^[^a-z]+", "", k)[:40].rstrip("-")
    return k if KEY.match(k) else ""


def field(model, name):
    return next((f for f in model["fields"] if f["name"] == name), None)


def check_values(model, values, allowed, units=None):
    """(geprüfte Werte, Fehler) -- nur Felder aus `allowed`; die Prüfung ist
    gates.validate (RFC-0152 D4: eine Prüfung für Tor, Formular, Schritt).
    Eine Person ist Text. Eine Einheit ist ihr Kürzel: mit `units` (den Kürzeln
    des Mandanten, Stufe 2) wird ein unbekanntes abgelehnt; ohne bleibt es Text."""
    spec = []
    for name in allowed:
        f = field(model, name)
        if not f:
            continue
        g = {"name": name, "type": f["type"] if f["type"] in gates.TYPES else "text",
             "required": False, "to": "tech"}
        if g["type"] == "text":
            g["max"] = f.get("max", 200)
        if f["type"] == "choice":
            g["choices"] = f["choices"]
        spec.append(g)
    vals, errs = gates.validate(spec, values)
    if units is not None:
        for name in allowed:
            f = field(model, name)
            v = str(vals.get(name) or "").strip() if f and f["type"] == "unit" else ""
            if v and v not in units:
                errs.append(f"{f['label']}: die Einheit „{v}“ gibt es nicht")
    return vals, errs


def start_form(model):
    """Stufe 3 (§8, D9): das Startformular für eine Webseite -- nur wenn der Start
    `oaap:public="true"` trägt und Felder schreibt. -> None oder die Feldliste
    (je Feld: name, type, label, description, required, max/choices); das Modell
    selbst sieht die Seite nie."""
    s = model["steps"][model["start"]]
    if not (s.get("public") and s.get("writes")):
        return None
    out = []
    for n in s["writes"]:
        f = dict(field(model, n))
        f["required"] = n in s.get("requires", ())
        out.append(f)
    return out


def missing(model, step, context):
    """Pflichtfelder eines Schritts, die im Kontext noch leer sind."""
    out = []
    for n in step.get("requires", ()):
        if field(model, n)["type"] == "yesno":
            if n not in context:          # nein ist eine Antwort, fehlt ist keine
                out.append(n)
        elif context.get(n) in (None, ""):
            out.append(n)
    return out


def after(model, sid, option=None):
    """Der nächste Schritt nach `sid` (bei einer Entscheidung: dieser Option)."""
    s = model["steps"][sid]
    for fid in s["out"]:
        f = model["flows"][fid]
        if s["kind"] != "decision" or f["option"] == option:
            return f["to"]
    raise ValueError(f"{sid}: kein Ausgang" + (f" für die Option {option!r}" if option else ""))


def settle(model, sid, context):
    """Von `sid` aus weiter bis zu einem Schritt, der auf jemanden wartet.
    -> (Schritt-id, [automatische Entscheidungen als (id, Option)])."""
    auto, seen = [], set()
    while True:
        if sid in seen:
            raise ValueError(f"{sid}: Schleife aus Regeln ohne Aufgabe")
        seen.add(sid)
        s = model["steps"][sid]
        if s["kind"] == "decision" and s.get("rule_parsed"):
            opt = RULE_OPTIONS[0] if eval_rule(s["rule_parsed"], context) else RULE_OPTIONS[1]
            auto.append((sid, opt))
            sid = after(model, sid, opt)
            continue
        if s["kind"] == "start":
            sid = after(model, sid)
            continue
        return sid, auto


def options(model, sid):
    s = model["steps"][sid]
    return [model["flows"][f]["option"] for f in s["out"]]


def step_label(model, sid):
    s = model["steps"].get(sid) or {}
    return s.get("name") or sid


# ------------------------------------------------------------ Stufe 4 (0.30.0)

def seconds(iso):
    """Eine ISO-Dauer in Sekunden; ein Monat zählt 30, ein Jahr 365 Tage."""
    m = ISO_DURATION.match(iso or "")
    if not m:
        raise ValueError(f"keine ISO-Dauer: {iso!r}")
    g = m.groups()
    y, mo, w, d, h, mi, s = (int(x[:-1]) if x else 0 for x in g[:4] + g[5:])
    return ((((y * 365 + mo * 30 + w * 7 + d) * 24 + h) * 60 + mi) * 60) + s


def ins(model, sid):
    """Die Flüsse in einen Schritt (ein Modell aus 0.26–0.29 kennt `in` noch nicht)."""
    s = model["steps"][sid]
    if "in" in s:
        return s["in"]
    return sorted(fid for fid, f in model["flows"].items() if f["to"] == sid)


def out_flows(model, sid, option=None):
    """Die Flüsse, die `sid` verlassen: bei einer Entscheidung der der Option, sonst alle
    (eine Aufgabe hat genau einen, ein paralleles Gateway mehrere)."""
    s = model["steps"][sid]
    if s["kind"] == "decision":
        for fid in s["out"]:
            if model["flows"][fid]["option"] == option:
                return [fid]
        raise ValueError(f"{sid}: kein Ausgang für die Option {option!r}")
    return list(s["out"])


def walk(model, context, todo, joins, limit=500):
    """Die Wege gehen weiter, bis jeder an einem Schritt wartet oder an einem Ende ankommt.
    `todo`: [(Fluss-id oder None, Schritt-id)]; `joins`: {Gateway: [angekommene Flüsse]}
    (wird geändert). -> {"wait", "auto", "joined", "held", "ends"}:
    wartende Schritte, Regel-Entscheidungen (id, Option), zusammengeführte und noch
    wartende Gateways, erreichte Enden."""
    out = {"wait": [], "auto": [], "joined": [], "held": [], "ends": []}
    todo, n = list(todo), 0
    while todo:
        n += 1
        if n > limit:
            raise ValueError("Schleife aus Regeln ohne Aufgabe")
        via, sid = todo.pop(0)
        s = model["steps"][sid]
        k = s["kind"]
        if k == "start":
            todo += [(f, model["flows"][f]["to"]) for f in s["out"]]
        elif k == "decision" and s.get("rule_parsed"):
            opt = RULE_OPTIONS[0] if eval_rule(s["rule_parsed"], context) else RULE_OPTIONS[1]
            out["auto"].append((sid, opt))
            todo += [(f, model["flows"][f]["to"]) for f in out_flows(model, sid, opt)]
        elif k == "parallel":
            need = set(ins(model, sid))
            got = set(joins.get(sid, ())) | ({via} if via else set())
            if len(need) <= 1 or got >= need:
                joins.pop(sid, None)
                if len(need) > 1:
                    out["joined"].append(sid)
                todo += [(f, model["flows"][f]["to"]) for f in s["out"]]
            else:
                joins[sid] = sorted(got)
                out["held"].append(sid)
        elif k == "end":
            out["ends"].append(sid)
        elif sid not in out["wait"]:
            out["wait"].append(sid)
    return out


def active_of(st):
    """Die Schritte, an denen ein Vorgang JETZT steht: {Schritt: {since, assign, due, ...}}.
    Ein Vorgang aus 0.26–0.29 kennt nur `at`; er bekommt hier seinen einen Schritt."""
    if st.get("done"):
        return st.setdefault("active", {}) if "active" in st else {}
    if "active" not in st:
        at = st.get("at")
        st["active"] = {}
        if at:
            a = {"since": st.get("since", "")}
            if st.get("assign"):
                a["assign"] = st["assign"]
            st["active"][at] = a
    return st["active"]


# ---- das Diagramm (§9): aus den BPMN-DI-Angaben des Modells, ohne Skript

_DIAGRAMS = {}


def diagram(xml):
    """{"shapes": {id: (x, y, w, h)}, "edges": {id: [(x, y), ...]}, "box": (x0, y0, x1, y1)}
    aus den BPMNDI-Angaben -- oder None, wenn das Modell keine hat (von Hand geschrieben)."""
    if isinstance(xml, str):
        xml = xml.encode("utf-8")
    key = hash(bytes(xml))
    if key in _DIAGRAMS:
        return _DIAGRAMS[key]
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    shapes, edges = {}, {}
    for sh in root.iter(f"{{{BPMNDI}}}BPMNShape"):
        b = sh.find(f"{{{DC}}}Bounds")
        if b is None:
            continue
        try:
            shapes[sh.get("bpmnElement") or ""] = tuple(float(b.get(k) or 0) for k in ("x", "y", "width", "height"))
        except ValueError:
            continue
    for ed in root.iter(f"{{{BPMNDI}}}BPMNEdge"):
        pts = []
        for wp in ed.findall(f"{{{DI}}}waypoint"):
            try:
                pts.append((float(wp.get("x") or 0), float(wp.get("y") or 0)))
            except ValueError:
                pass
        if len(pts) >= 2:
            edges[ed.get("bpmnElement") or ""] = pts
    if not shapes:
        out = None
    else:
        xs = [x for x, y, w, h in shapes.values()] + [x + w for x, y, w, h in shapes.values()]
        ys = [y for x, y, w, h in shapes.values()] + [y + h for x, y, w, h in shapes.values()]
        for pts in edges.values():
            xs += [p[0] for p in pts]
            ys += [p[1] for p in pts]
        out = {"shapes": shapes, "edges": edges, "box": (min(xs) - 20, min(ys) - 20, max(xs) + 20, max(ys) + 20)}
    if len(_DIAGRAMS) > 64:
        _DIAGRAMS.clear()
    _DIAGRAMS[key] = out
    return out


def _wrap(text, width):
    """Ein Name in Zeilen, die in eine Breite passen (etwa 6,5 px je Zeichen)."""
    per = max(4, int(width / 6.5))
    words, lines, cur = (text or "").split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > per:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    lines = lines[:4]
    return [ln if len(ln) <= per else ln[:per - 1] + "…" for ln in lines]


def svg(model, di, now=(), done=(), counts=None, links=None, late=()):
    """Das Diagramm als SVG: `now` die Schritte, an denen der Vorgang steht (markiert),
    `done` die erledigten (blass gefüllt), `counts` {Schritt: Zahl} als Abzeichen
    (Prozessansicht), `links` {Schritt: URL}, `late` überfällige Schritte (rot)."""
    if not di:
        return ""
    e = html.escape
    x0, y0, x1, y1 = di["box"]
    w, h = x1 - x0, y1 - y0
    now, done, late = set(now), set(done), set(late)
    counts = counts or {}
    links = links or {}
    out = [f"<svg class=bpmn xmlns='http://www.w3.org/2000/svg' viewBox='{x0:.0f} {y0:.0f} {w:.0f} {h:.0f}' "
           f"style='max-width:100%;width:{w:.0f}px;height:auto' role=img aria-label='Ablauf {e(model.get('name') or '')}'>"
           "<defs><marker id=bpmn-arrow viewBox='0 0 10 10' refX=10 refY=5 markerWidth=7 markerHeight=7 "
           "orient=auto-start-reverse><path d='M0,0 L10,5 L0,10 z' fill='#555'/></marker></defs>"]
    for lid, lane in (model.get("lanes") or {}).items():
        b = di["shapes"].get(lid)
        if b:
            x, y, bw, bh = b
            out.append(f"<rect x='{x}' y='{y}' width='{bw}' height='{bh}' fill='none' stroke='#bbb'/>"
                       f"<text x='{x + 14}' y='{y + bh / 2}' font-size='12' fill='#666' text-anchor=middle "
                       f"transform='rotate(-90 {x + 14} {y + bh / 2})'>{e(lane.get('name') or lid)}</text>")
    for fid, pts in di["edges"].items():
        if fid not in model["flows"]:
            continue
        d = " ".join(f"{x:.0f},{y:.0f}" for x, y in pts)
        out.append(f"<polyline points='{d}' fill='none' stroke='#555' stroke-width='1.2' marker-end='url(#bpmn-arrow)'/>")
        opt = model["flows"][fid].get("option") or model["flows"][fid].get("name")
        if opt:
            mx, my = pts[len(pts) // 2 - 1] if len(pts) > 2 else ((pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2)
            out.append(f"<text x='{mx + 4:.0f}' y='{my - 4:.0f}' font-size='11' fill='#555'>{e(opt[:30])}</text>")
    for sid, s in model["steps"].items():
        b = di["shapes"].get(sid)
        if not b:
            continue
        x, y, bw, bh = b
        k = s["kind"]
        cls = "now" if sid in now else ("done" if sid in done else "")
        stroke = "#c62828" if sid in late else ("#1565c0" if sid in now else "#333")
        sw = 3 if sid in now or sid in late else 1.3
        fill = "#e3f2fd" if sid in now else ("#eeeeee" if sid in done else "#fff")
        shape = ""
        if k in ("task", "service", "call"):
            shape = (f"<rect x='{x}' y='{y}' width='{bw}' height='{bh}' rx='8' fill='{fill}' stroke='{stroke}' "
                     f"stroke-width='{max(sw, 3.5) if k == 'call' else sw}'/>")
            if k == "service":
                shape += f"<text x='{x + 6}' y='{y + 14}' font-size='12' fill='#555'>⚙</text>"
            lines = _wrap(s.get("name") or sid, bw - 8)
            ty = y + bh / 2 - (len(lines) - 1) * 7 + 4
            shape += "".join(f"<text x='{x + bw / 2}' y='{ty + i * 14:.0f}' font-size='12' text-anchor=middle>{e(ln)}</text>"
                             for i, ln in enumerate(lines))
        elif k in ("decision", "parallel"):
            cx, cy = x + bw / 2, y + bh / 2
            shape = (f"<polygon points='{cx},{y} {x + bw},{cy} {cx},{y + bh} {x},{cy}' fill='{fill}' stroke='{stroke}' "
                     f"stroke-width='{sw}'/>")
            if k == "parallel":
                shape += (f"<path d='M{cx - 9},{cy} H{cx + 9} M{cx},{cy - 9} V{cy + 9}' stroke='#333' stroke-width='3'/>")
            else:
                shape += (f"<path d='M{cx - 7},{cy - 7} L{cx + 7},{cy + 7} M{cx + 7},{cy - 7} L{cx - 7},{cy + 7}' "
                          f"stroke='#333' stroke-width='3'/>")
            if s.get("name") and s["name"] != sid:
                shape += f"<text x='{cx}' y='{y - 6}' font-size='11' text-anchor=middle fill='#444'>{e(s['name'][:40])}</text>"
        else:
            r = min(bw, bh) / 2
            cx, cy = x + bw / 2, y + bh / 2
            width = 3.5 if k == "end" else 1.5
            shape = (f"<circle cx='{cx}' cy='{cy}' r='{r}' fill='{fill}' stroke='{stroke if cls else '#333'}' "
                     f"stroke-width='{max(width, sw) if cls else width}'"
                     + (" stroke-dasharray='4 2'" if k == "boundary" and not s.get("interrupting", True) else "") + "/>")
            if k in ("boundary", "wait"):
                shape += (f"<circle cx='{cx}' cy='{cy}' r='{r - 4}' fill='none' stroke='#333'/>"
                          f"<path d='M{cx},{cy} V{cy - r + 7} M{cx},{cy} L{cx + r / 3:.1f},{cy}' stroke='#333'/>")
            if s.get("name") and s["name"] != sid:
                shape += (f"<text x='{cx}' y='{y + bh + 14}' font-size='11' text-anchor=middle fill='#444'>"
                          f"{e(s['name'][:40])}</text>")
        n = counts.get(sid)
        if n:
            bx, by = x + bw, y
            shape += (f"<circle cx='{bx}' cy='{by}' r='11' fill='{'#c62828' if sid in late else '#1565c0'}'/>"
                      f"<text x='{bx}' y='{by + 4}' font-size='11' fill='#fff' text-anchor=middle>{n}</text>")
        g = f"<g class='bpmn-{k} {cls}' data-step='{e(sid)}'><title>{e(s.get('name') or sid)}</title>{shape}</g>"
        if sid in links:
            g = f"<a href='{e(links[sid])}'>{g}</a>"
        out.append(g)
    out.append("<text x='%.0f' y='%.0f' font-size='9' fill='#999' text-anchor=end>gezeichnet aus dem Modell</text>"
               % (x1 - 4, y1 - 4))
    return "".join(out) + "</svg>"
