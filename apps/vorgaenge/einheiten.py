"""Einheiten und Rollen (RFC-0152 Stufe 2, I-95): wer einen Schritt tut.

Die Einheiten des Mandanten liegen im Zwilling -- als Objekte des Typs
`Organisationseinheit` mit Kürzel und der Beziehung „ist Teil von“, für jede
App lesbar. Diese App besitzt den Typ (Manifest `data_model`) und legt
Einheiten auf der Seite „Rollen“ an. Der Client ist `twin.py`, dieselbe
Datei wie in raci und den anderen Apps mit Zwilling.

Die Halter (Weg 1, Entscheidung 14.12.) liegen in der Ablage dieser App,
nicht im Zwilling: Person oder Bereich je Einheit und Rolle. Ein Bereich
steht für das Team; seine Zuständigen kennt die App. Realm-Teams als Halter
und der Reiter im Portal folgen, wenn Apps Teams lesen können.

`resolve(...)` ist die Auflösung aus §5, ohne Netz und ohne Ablage:

1. die Halter der Rolle an der Einheit;
2. keine -> die obere Einheit, und so fort bis zur Wurzel;
3. keine -> die Zuständigen des Bereichs des Vorgangs (wie in Stufe 1);
4. keine -> der Schritt wartet sichtbar, die Leitung erfährt es im Verlauf.

Das Ergebnis trägt den Pfad als Text, damit jede Zuordnung im Nachhinein
erklärbar ist (§11: kein Schritt wird still zugeordnet).
"""
import threading
import time

import twin

UNIT_TYPE = "Organisationseinheit"
GROUP = "vorgaenge.einheit"
ATTR_CODE = "Kuerzel"
REL_PARENT = "teilVonEinheit"
CACHE_SECONDS = 30


class Unavailable(Exception):
    """Die Einheiten sind gerade nicht lesbar (kein Zwilling oder keine Verbindung)."""


def _attr(obj, key):
    g = (obj.get("groups") or {}).get(GROUP) or {}
    v = (g.get("attributes") or {}).get(key)
    if isinstance(v, dict):
        v = v.get("value")
    return str(v or "").strip()


def _parent(obj):
    g = (obj.get("groups") or {}).get(GROUP) or {}
    for r in g.get("relations") or []:
        if r.get("key") == REL_PARENT and r.get("target"):
            return r["target"]
    return ""


def units_from_twin(objects):
    """Objekte des Zwillings -> [{id, code, title, parent}] (parent = id oder "")."""
    out = []
    for o in objects:
        code = _attr(o, ATTR_CODE)
        if code:
            out.append({"id": o["id"], "code": code, "title": o.get("title") or code,
                        "parent": _parent(o)})
    return out


class Source:
    """Liest die Einheiten aus dem Zwilling, merkt sie sich kurz (CACHE_SECONDS)
    und legt neue an. `load` ist austauschbar (Tests)."""

    def __init__(self, load=None, create=None):
        self._load = load or self._load_twin
        self._create = create or self._create_twin
        self._lock = threading.Lock()
        self._cached, self._at, self.truncated = None, 0.0, False

    @staticmethod
    def configured():
        return twin.configured()

    def _load_twin(self):
        try:
            objs, truncated = twin.list_objects(UNIT_TYPE)
        except twin.TwinError as e:
            raise Unavailable(f"Einheiten nicht lesbar ({e.status or 'keine Verbindung'})") from None
        self.truncated = truncated
        return units_from_twin(objs)

    @staticmethod
    def _create_twin(code, title, parent):
        rel = [{"key": REL_PARENT, "target": parent}] if parent else None
        try:
            return twin.create_object(UNIT_TYPE, title, GROUP, attributes={ATTR_CODE: code},
                                      relations=rel)
        except twin.TwinError as e:
            raise Unavailable(f"Anlegen abgelehnt ({e.status or 'keine Verbindung'}): "
                              f"{str(e.detail)[:200]}") from None

    def units(self, fresh=False):
        with self._lock:
            if fresh or self._cached is None or time.monotonic() - self._at > CACHE_SECONDS:
                self._cached = self._load()
                self._at = time.monotonic()
            return list(self._cached)

    def try_units(self):
        """(Einheiten, Fehlertext) -- nie eine Ausnahme."""
        try:
            return self.units(), ""
        except Unavailable as e:
            return [], str(e)

    def codes(self):
        """Die Kürzel, oder None, wenn sie nicht lesbar sind (dann prüft niemand dagegen)."""
        units, err = self.try_units()
        return None if err else {u["code"] for u in units}

    def create(self, code, title, parent):
        code, title = (code or "").strip(), (title or "").strip()
        if not code or len(code) > 40 or any(ch.isspace() for ch in code):
            raise ValueError("Kürzel: 1 bis 40 Zeichen ohne Leerzeichen, z. B. HH-VT.")
        if not title or len(title) > 120:
            raise ValueError("Name: 1 bis 120 Zeichen.")
        units = self.units(fresh=True)
        if any(u["code"].lower() == code.lower() for u in units):
            raise ValueError(f"Das Kürzel {code} gibt es schon.")
        if parent and parent not in {u["id"] for u in units}:
            raise ValueError("Diese obere Einheit gibt es nicht.")
        made = self._create(code, title, parent)
        with self._lock:
            self._cached = None
        return made


def chain(units, code):
    """Die Einheit mit diesem Kürzel und ihre oberen bis zur Wurzel (ohne Kreise)."""
    by_code = {u["code"]: u for u in units}
    by_id = {u["id"]: u for u in units}
    out, seen = [], set()
    u = by_code.get(code)
    while u and u["id"] not in seen:
        out.append(u)
        seen.add(u["id"])
        u = by_id.get(u["parent"])
    return out


def resolve(role, code, units, holders, queue, queue_title, queue_people, field_label="", err=""):
    """Die Auflösung aus §5.

    holders: [{unit (id), role, kind (person|queue), ref, name}]
    queue_people: Zahl der Zuständigen im Bereich des Vorgangs.
    -> {"role", "unit", "via" (unit|queue|none), "at", "holders": [{kind, ref, name}], "path"}
    """
    head = f"{role} für {code}" if code else role
    path = []
    if err:
        path.append(err)
    elif not code:
        path.append(f"Feld „{field_label}“ leer" if field_label else "keine Einheit")
    else:
        ch = chain(units, code)
        if not ch:
            path.append(f"Einheit „{code}“ unbekannt")
        for u in ch:
            here = [h for h in holders if h["unit"] == u["id"] and h["role"] == role]
            if here:
                names = ", ".join(("Bereich " if h["kind"] == "queue" else "") + h["name"] for h in here)
                path.append(f"{u['code']}: {names}")
                return {"role": role, "unit": code, "via": "unit", "at": u["code"],
                        "holders": [{"kind": h["kind"], "ref": h["ref"], "name": h["name"]} for h in here],
                        "path": f"{head}: " + " → ".join(path)}
            path.append(f"{u['code']}: nicht besetzt")
    if queue_people:
        path.append(f"Bereich {queue_title}")
        return {"role": role, "unit": code, "via": "queue", "at": "",
                "holders": [{"kind": "queue", "ref": queue, "name": queue_title}],
                "path": f"{head}: " + " → ".join(path)}
    path.append(f"niemand hat die Rolle {role}" + (f" für {code}" if code else "") + " – der Schritt wartet")
    return {"role": role, "unit": code, "via": "none", "at": "", "holders": [],
            "path": f"{head}: " + " → ".join(path)}
