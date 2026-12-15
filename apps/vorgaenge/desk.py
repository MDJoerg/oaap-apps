"""Der Schreibtisch im Chat (RFC-0138 §3, §5) -- rein.

Was an einem Vorgang auf eine Person wartet, als Zahlen, Listen und eine
Karte mit den Aktionen, die die App dieser Person gerade erlaubt. Die Regeln
kommen von außen (`rules`, dieselben Funktionen wie die Seiten der App):
can_see, can_comment, can_read_internal, can_set_roles, next_statuses,
visible_entries, is_assignee. Kein eigener Maßstab -- „zwei Wege, eine Regel“.

Nichts hier liest eine Datei oder die Uhr; `now` ist eine ISO-Zeit.
"""
import time
from calendar import timegm

STALE_DAYS = 5                 # D5: „ohne Bewegung“ nach 5 Tagen (Einstellung je Mandant)
# 0.32.0 (V31): „unassigned“ -- offen in den eigenen Bereichen, weder verantwortlich
# noch zugewiesen ist jemand; sonst zeigte der Schreibtisch 0, obwohl Arbeit liegt
TILES = ("decide", "assigned", "unassigned", "new_today", "new_week", "stale", "reported")
TILE_LABEL = {"decide": "Bei mir zur Entscheidung", "assigned": "Mir zugeordnet",
              "unassigned": "Offen im Bereich, niemandem zugeordnet",
              "new_today": "Neu heute", "new_week": "Neu diese Woche",
              "stale": "Ohne Bewegung", "reported": "Gemeldet, wartet auf mich"}
LIST_MAX = 100
ENTRIES_MAX = 12
WAITING = ("plan", "draft")


def _epoch(iso):
    try:
        return timegm(time.strptime(str(iso)[:19], "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, TypeError):
        return 0


def own_queues(who, queues, all_areas=False):
    """D4: die eigenen Bereiche (Zuständige) -- mit `all_areas` jeder lesbare,
    nur für den tenant_admin (und den Admin der App)."""
    if all_areas and (who.tenant_admin or who.admin):
        return [q["id"] for q in queues if who.may("read", q["id"])]
    return sorted(q for q in (who.members or {}) if any(x["id"] == q for x in queues))


def pending_plans(c):
    """Geplante Schritte eines Spezialisten ohne Entscheidung: [entry]."""
    decided = {e["data"].get("plan") for e in c["entries"] if e["type"] == "approval"}
    return [e for e in c["entries"] if e["type"] == "spec"
            and (e.get("data") or {}).get("kind") in WAITING and e["seq"] not in decided]


def open_consults(c, uid):
    return [k for k in c.get("consults") or [] if k.get("target") == uid and not k.get("answered")]


def decides(who, c, rules):
    """Wartet dieser Vorgang auf eine Entscheidung DIESER Person?"""
    if c["status"] in rules.ended:
        return False
    if who.may("triage", c["queue"]) and any(e["actor"] != who.id for e in pending_plans(c)):
        return True
    return bool(open_consults(c, who.id))


def tile_of(who, c, now, queues, rules, stale_days=STALE_DAYS):
    """Die Kacheln, in die ein (vollständiger) Vorgang fällt."""
    out = set()
    is_open = c["status"] in rules.open_statuses
    if decides(who, c, rules):
        out.add("decide")
    mine = who.id and who.id in (c.get("responsible"), c.get("assignee"))
    if is_open and mine:
        out.add("assigned")
        if _epoch(now) - _epoch(c.get("updated")) >= stale_days * 86400:
            out.add("stale")
    if is_open and c["queue"] in queues:
        if not c.get("responsible") and not c.get("assignee"):
            out.add("unassigned")
        age = _epoch(now) - _epoch(c.get("created"))
        if str(c.get("created") or "")[:10] == str(now)[:10]:
            out.add("new_today")
        if age < 7 * 86400:
            out.add("new_week")
    if c.get("reporter") == who.id and c["status"] in ("waiting_reporter", "answered"):
        out.add("reported")
    return out


def figures(who, cases, now, queues, rules, kind_of, stale_days=STALE_DAYS):
    """{tiles: {tile: n}, by_queue: {q: n}, by_kind: {k: n}} über die
    Vorgänge, die die Person sieht. by_queue/by_kind: offene in den eigenen
    Bereichen (eine Kachel „nach Bereich“, „nach Art“)."""
    tiles = {t: 0 for t in TILES}
    by_queue, by_kind = {}, {}
    for c in cases:
        if not rules.can_see(who, c):
            continue
        for t in tile_of(who, c, now, queues, rules, stale_days):
            tiles[t] += 1
        if c["status"] in rules.open_statuses and c["queue"] in queues:
            by_queue[c["queue"]] = by_queue.get(c["queue"], 0) + 1
            k = kind_of(c)
            by_kind[k] = by_kind.get(k, 0) + 1
    return {"tiles": tiles, "by_queue": by_queue, "by_kind": by_kind}


def listing(who, cases, now, queues, rules, kind_of, tile="", queue="", kind="",
            stale_days=STALE_DAYS):
    out = []
    for c in cases:
        if not rules.can_see(who, c):
            continue
        if tile and tile not in tile_of(who, c, now, queues, rules, stale_days):
            continue
        if (queue or kind) and not (c["status"] in rules.open_statuses and c["queue"] in queues):
            continue
        if queue and c["queue"] != queue:
            continue
        if kind and kind_of(c) != kind:
            continue
        out.append(c)
    out.sort(key=lambda c: str(c.get("updated") or ""), reverse=True)
    return out[:LIST_MAX]


def actions(who, c, rules):
    """Was die Karte anbietet -- genau das, was case_post annähme (§3.2)."""
    acts = {}
    if rules.can_comment(who, c):
        acts["comment"] = {"internal": bool(rules.can_read_internal(who, c))}
    nxt = rules.next_statuses(who, c)
    if nxt:
        label = getattr(rules, "status_label", {}) or {}
        acts["status"] = {"to": [{"status": x, "label": label.get(x, x)} for x in nxt]}
    if rules.can_set_roles(who, c) and c.get("responsible") != who.id \
            and c["status"] not in rules.ended:
        acts["take"] = {}
    if c["status"] not in rules.ended and who.may("triage", c["queue"]):
        plans = [e for e in pending_plans(c) if e["actor"] != who.id]
        if plans:
            acts["freigabe"] = {"plans": [
                {"seq": e["seq"], "kind": e["data"].get("kind"), "text": e.get("text") or "",
                 "tool": e["data"].get("tool") or "", "target": e["data"].get("target") or "",
                 "arguments": e["data"].get("arguments") or {}, "by": e.get("actor_name") or ""}
                for e in plans]}
    cons = open_consults(c, who.id)
    if cons and c["status"] not in rules.ended:
        asked = {e["seq"]: e for e in c["entries"] if e["type"] == "consult"}
        acts["rat"] = {"consults": [{"seq": k["seq"],
                                     "text": (asked.get(k["seq"]) or {}).get("text") or "",
                                     "by": (asked.get(k["seq"]) or {}).get("actor_name") or ""}
                                    for k in cons]}
    return acts
