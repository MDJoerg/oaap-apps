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

Was in Stufe 1 noch nicht läuft (parallele Gateways, Aufrufe, Service-
Aufgaben, Start mit Zeitgeber oder Nachricht), lehnt das Hochladen ab, damit
kein Vorgang an einem Schritt hängen bleibt, den niemand ausführt. Fristen
(Grenzereignisse mit Zeitgeber, `oaap:deadline`) werden angenommen und
angezeigt; sie wirken ab Stufe 4.
"""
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
    "callActivity": "call",
}
# in der Teilmenge, aber erst in einer späteren Stufe ausgeführt
LATER = {"service": "Stufe 5", "parallel": "Stufe 4", "call": "Stufe 5"}
STRUCTURE = {"sequenceFlow", "laneSet", "extensionElements", "documentation"}
EVENT_DEFS = {
    "startEvent": {None, "timerEventDefinition", "messageEventDefinition"},
    "endEvent": {None},
    "boundaryEvent": {"timerEventDefinition"},
}
ISO_DURATION = re.compile(r"^P(?!$)(\d+Y)?(\d+M)?(\d+W)?(\d+D)?(T(?=\d)(\d+H)?(\d+M)?(\d+S)?)?$")
RULE_TOKEN = re.compile(
    r'\s*(?:(?P<num>-?\d+(?:\.\d+)?)|(?P<str>"[^"]*")|(?P<op>>=|<=|!=|=|>|<)'
    r'|(?P<word>[a-z][a-z0-9_]*)|(?P<paren>[()]))')
# eine Entscheidung mit Regel: wahr -> ja, falsch -> nein
RULE_OPTIONS = ("ja", "nein")
TEXT_MAX = 2000
KIND_WORD = {"start": "Start", "end": "Ende", "task": "Aufgabe", "decision": "Entscheidung",
             "boundary": "Frist", "service": "Service-Aufgabe", "parallel": "Parallel",
             "call": "Aufruf"}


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
        if s["kind"] == "boundary" and steps.get(s.get("on"), {}).get("kind") != "task":
            bad.append(f"{sid}: eine Frist hängt an einer Aufgabe")
    for s in steps.values():
        s["out"] = sorted(out.get(s["id"], []))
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
            if t == "startEvent" and d:
                bad.append(f"{eid}: Start mit Zeitgeber oder Nachricht erst ab Stufe 4")
            if d == "timerEventDefinition":
                dur = el.find(f".//{{{BPMN}}}timeDuration")
                s["timer"] = (dur.text or "").strip() if dur is not None else ""
                if not ISO_DURATION.match(s["timer"]):
                    bad.append(f"{eid}: Zeitgeber ist keine ISO-Dauer (z. B. P2D)")
            if t == "boundaryEvent":
                s["on"] = el.get("attachedToRef") or ""
                s["interrupting"] = el.get("cancelActivity", "true") == "true"
        if kind == "start":
            s["public"] = a.get("public") == "true"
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
            "start": starts[0]}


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
