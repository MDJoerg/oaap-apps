"""Die Regeln von bestand ohne Ein- und Ausgabe (RFC-0123 §4-§7, §9, §10) --
von der App und den Tests benutzt.

Der Speicher (`doc`) ist ein dict:

    accounts  {aid: {title, root, counter}}
    nodes     {oid: {account, parent, article, version, status, title, pos,
                     data, contact, user_id}}
    people    {user_id: {account, node}}
    carts     {"<user>|<aid>": {number, positions: [{pos, article, version,
                                 parent, data, title}]}}
    orders    {aid: [{number, by, by_id, at, positions: [...], quote}]}
    bundles   {aid: [{number, order, queue, nodes, case, state, ...}]}
    log       {aid: [{at, by, what, ref}]}       nur anhängen (§10 Nr. 6)

`parent` einer Warenkorbposition ist eine Objektkennung des Bestands oder
"pos:<Position>" desselben Warenkorbs (D11). Ein Knoten ist Kontext, wenn sein
Status das `context_from` seines Artikels erreicht hat, er nicht abgebaut wird
und weder er noch ein Knoten darüber gesperrt ist (§5.2).

Stufe 2 (§6, §5.4, §8): Positionen mit `quote_required` und alles, was im
selben Warenkorb darunter hängt, bleiben `configured`, bis der Dienstleister
ein Angebot abgibt (`offered`) und der Kunde es als Ganzes annimmt (D19). Eine
Leistung (route service) geht, sobald sie beauftragt ist und ihr Elternknoten
übergeben, als Bündel an einen Vorgang; dessen Status kommt als Ereignis zurück
(D15, RFC-0127).
"""
import json
import re

ACCOUNT = "account"
PROVIDER_ROLES = {"admin", "keyuser", "tenant_admin"}
RIGHTS = {"account_admin": {"see", "order", "lock", "manage_contacts", "accept_quote"},
          "responsible": {"see", "order", "lock"}}
ROLE_TEXT = {"account_admin": "Kontoverwaltung", "responsible": "Verantwortlich"}
STATUS_TEXT = {"configured": "konfiguriert", "offered": "angeboten", "ordered": "beauftragt",
               "in_work": "in Arbeit", "handed_over": "übergeben", "dismantling": "im Rückbau",
               "dismantled": "rückgebaut", "cancelled": "storniert"}
LIFECYCLE = ["configured", "offered", "ordered", "in_work", "handed_over"]
GONE = {"dismantling", "dismantled", "cancelled"}
NOT_YET = {"configured", "offered", "ordered", "in_work"}
FREE_CANCEL = {"configured", "offered"}      # §5.4 Nr. 3: frei bis angeboten
ASK_CANCEL = {"ordered", "in_work"}          # ab beauftragt: eine Bitte an den Dienstleister
# Status eines Vorgangs (vorgaenge) -> was er für das Bündel heißt (§8.3)
CASE_DONE = {"answered", "closed"}
CASE_FAILED = {"rejected"}
QUOTE_DAYS = 14
BUNDLE_TEXT = {"unsent": "nicht gesendet", "sent": "gesendet", "in_work": "in Arbeit",
               "done": "erledigt", "failed": "abgelehnt"}
QUOTE_TEXT = {"open": "wartet auf Angebot", "offered": "Angebot liegt vor",
              "accepted": "angenommen", "declined": "abgelehnt", "expired": "abgelaufen",
              "rejected": "vom Dienstleister abgelehnt", "cancelled": "storniert"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
POS_STEP = 10


class Refused(ValueError):
    """Ein Satz, den die Seite zeigt (nie mit Daten eines anderen Kontos)."""


# ------------------------------------------------------------------ wer ist wer
class Who:
    """Eine Person in einem Konto: Dienstleister (alles) oder Ansprechpartner mit
    Zuständigkeiten [(Knoten, Rolle)] aus dem Zwilling (D13)."""

    def __init__(self, user, user_id, roles, account=None, node=None, duties=()):
        self.user, self.user_id = user, user_id
        self.roles = set(roles)
        self.provider = bool(self.roles & PROVIDER_ROLES)
        self.account, self.node = account, node
        self.duties = list(duties)

    def key(self, aid):
        return f"{self.user_id or self.user}|{aid}"


def path_up(doc, oid):
    """[oid, Elternknoten, ..., Wurzel] im Bestand."""
    out, seen = [], set()
    nodes = doc.get("nodes", {})
    while oid and oid in nodes and oid not in seen:
        seen.add(oid)
        out.append(oid)
        oid = nodes[oid].get("parent")
    return out


def rights_at(doc, who, oid):
    """Die Rechte der Person an einem Knoten: geerbt den Baum hinunter (§9.1)."""
    node = doc.get("nodes", {}).get(oid)
    if node is None:
        return set()
    if who.provider:
        return set().union(*RIGHTS.values())
    if node.get("account") != who.account:
        return set()
    path = set(path_up(doc, oid))
    out = set()
    for duty_node, role in who.duties:
        if duty_node in path:
            out |= RIGHTS.get(role, set())
    return out


def visible_roots(doc, who, aid):
    """Die obersten Knoten, die die Person in diesem Konto sieht."""
    acc = doc.get("accounts", {}).get(aid)
    if acc is None:
        return []
    if who.provider:
        return [acc["root"]]
    if who.account != aid:
        return []
    roots = [n for n, _r in who.duties if n in doc.get("nodes", {})
             and doc["nodes"][n].get("account") == aid]
    # ein Knoten, der unter einem anderen sichtbaren liegt, ist keine eigene Wurzel
    out = []
    for n in roots:
        above = set(path_up(doc, n)[1:])
        if not above & set(roots) and n not in out:
            out.append(n)
    return out


def is_account_admin(doc, who, aid):
    """Die Kontoverwaltung dieses Kontos: Ansprechpartner mit der Rolle
    account_admin an der Wurzel. Nur sie bekommt das Ticket einer Freigabe
    (RFC-0145 D16), der Dienstleister nicht."""
    acc = doc.get("accounts", {}).get(aid)
    if acc is None or who.provider or who.account != aid:
        return False
    return any(n == acc["root"] and r == "account_admin" for n, r in who.duties)


def children(doc, oid):
    return sorted((k for k, n in doc.get("nodes", {}).items() if n.get("parent") == oid),
                  key=lambda k: (doc["nodes"][k].get("title") or "").lower())


def locked_at(doc, oid):
    """Der gesperrte Knoten auf dem Pfad nach oben, oder None (§5.4 Nr. 1)."""
    for k in path_up(doc, oid):
        if doc["nodes"][k].get("locked"):
            return k
    return None


def reached(status, ctx_from):
    if status in GONE or status not in LIFECYCLE:
        return False
    return LIFECYCLE.index(status) >= LIFECYCLE.index(ctx_from if ctx_from in LIFECYCLE
                                                      else "handed_over")


def is_context(doc, oid):
    """§5.2: Status hat context_from erreicht, nicht im Rückbau, nicht gesperrt."""
    node = doc.get("nodes", {}).get(oid)
    if node is None:
        return False
    return reached(node.get("status"), node.get("context_from")) and locked_at(doc, oid) is None


# ------------------------------------------------------------------ Warenkorb
def cart_of(doc, who, aid):
    return doc.setdefault("carts", {}).get(who.key(aid)) or {"number": "", "positions": []}


def context_article(doc, cart, parent):
    """Der Artikel des Kontexts: 'account' für die Wurzel, sonst der Artikel des
    Knotens oder der Warenkorbposition."""
    if str(parent).startswith("pos:"):
        p = next((x for x in cart["positions"] if x["pos"] == parent[4:]), None)
        return p["article"] if p else None
    node = doc.get("nodes", {}).get(parent)
    return node.get("article") if node else None


def context_node(doc, cart, parent):
    """Der Bestandsknoten, an dem eine (verschachtelte) Warenkorbposition hängt."""
    seen = set()
    while str(parent).startswith("pos:") and parent not in seen:
        seen.add(parent)
        p = next((x for x in cart["positions"] if x["pos"] == parent[4:]), None)
        if p is None:
            return None
        parent = p["parent"]
    return parent if parent in doc.get("nodes", {}) else None


def why_not(doc, who, cart, parent, spec):
    """'' wenn der Artikel unter diesem Kontext bestellt werden darf, sonst der Grund."""
    ctx_art = context_article(doc, cart, parent)
    if ctx_art is None:
        return "Diesen Kontext gibt es nicht."
    if ctx_art not in (spec.get("under") or []):
        return "nicht unter diesem Knoten bestellbar"
    base = context_node(doc, cart, parent)
    if base is None:
        return "Diesen Kontext gibt es nicht."
    rights = rights_at(doc, who, base)
    if "order" not in rights:
        return "Sie sind für diesen Knoten nicht zuständig."
    if spec.get("contact") and "manage_contacts" not in rights:
        return "Ansprechpartner legt nur die Kontoverwaltung an."
    if locked_at(doc, base) is not None:
        return "Gesperrt: hier wird nichts mehr bestellt."
    if not str(parent).startswith("pos:") and not is_context(doc, parent):
        st = doc["nodes"][parent].get("status")
        return f"Der Knoten ist noch nicht nutzbar ({STATUS_TEXT.get(st, st)})."
    m = spec.get("max_per_context")
    if m:
        have = sum(1 for n in doc.get("nodes", {}).values()
                   if n.get("parent") == parent and n.get("article") == spec["key"]
                   and n.get("status") != "cancelled")
        have += sum(1 for p in cart["positions"] if p["parent"] == parent and p["article"] == spec["key"])
        if have >= m:
            return f"Höchstens {m} je Knoten."
    return ""


def form_data(spec, form):
    """Die Felder eines Artikels aus einem Formular, geprüft; wirft Refused."""
    out = {}
    for f in spec.get("fields") or []:
        v = str(form.get("f_" + f["key"], "")).strip()
        if not v:
            if f.get("required"):
                raise Refused(f"„{f['label']}“ fehlt.")
            continue
        if f["type"] == "email" and not EMAIL_RE.match(v):
            raise Refused(f"„{f['label']}“ ist keine E-Mail-Adresse.")
        if f["type"] == "int":
            try:
                v = int(v)
            except ValueError:
                raise Refused(f"„{f['label']}“ ist eine ganze Zahl.") from None
        if f["type"] == "choice" and v not in (f.get("values") or []):
            raise Refused(f"„{f['label']}“: bitte einen der angebotenen Werte wählen.")
        out[f["key"]] = v
    return out


def title_of(spec, data):
    if spec.get("contact"):
        return str(data.get("name") or "Ansprechpartner")
    first = next((str(data[f["key"]]) for f in spec.get("fields") or []
                  if f.get("required") and data.get(f["key"]) not in (None, "")), "")
    return f"{spec['title']} {first}".strip()


def next_pos(cart):
    return f"{(max((int(p['pos']) for p in cart['positions']), default=0) + POS_STEP):04d}"


def add_position(doc, who, aid, parent, spec, data):
    """Legt eine Position in den Warenkorb der Person (D6: einer je Person und
    Konto); die Positionskennung steht ab dem ersten Klick (D9, D16)."""
    carts = doc.setdefault("carts", {})
    cart = carts.get(who.key(aid))
    if cart is None:
        acc = doc["accounts"][aid]
        acc["counter"] = int(acc.get("counter") or 0) + 1
        cart = {"number": f"W-{acc['counter']:06d}", "positions": []}
        carts[who.key(aid)] = cart
    reason = why_not(doc, who, cart, parent, spec)
    if reason:
        raise Refused(reason)
    p = {"pos": next_pos(cart), "article": spec["key"], "version": spec["version"],
         "parent": parent, "data": data, "title": title_of(spec, data)}
    cart["positions"].append(p)
    return p


def remove_position(cart, pos):
    """Nimmt eine Position und alles, was im Warenkorb darunter hängt, heraus."""
    gone = {pos}
    changed = True
    while changed:
        changed = False
        for p in cart["positions"]:
            if p["parent"].startswith("pos:") and p["parent"][4:] in gone and p["pos"] not in gone:
                gone.add(p["pos"])
                changed = True
    cart["positions"] = [p for p in cart["positions"] if p["pos"] not in gone]
    return gone


# ------------------------------------------------------------------ Übernehmen
def unique_values(doc, aid, article, field):
    return {str((n.get("data") or {}).get(field)): k for k, n in doc.get("nodes", {}).items()
            if n.get("account") == aid and n.get("article") == article
            and n.get("status") != "cancelled" and (n.get("data") or {}).get(field) is not None}


def check_cart(doc, who, aid, cart, specs):
    """Alle Prüfungen vor dem Schreiben (§7.1); [(Position, Satz)], leer = gut."""
    problems = []
    seen = {}
    for p in cart["positions"]:
        spec = specs.get(p["article"])
        if spec is None:
            problems.append((p["pos"], "Der Artikel ist nicht mehr bestellbar."))
            continue
        if spec["version"] != p["version"]:
            problems.append((p["pos"], f"Es gilt jetzt Version {spec['version']} des Artikels -- "
                                       "Position bitte entfernen und neu anlegen."))
            continue
        trial = {"number": cart["number"],
                 "positions": [x for x in cart["positions"] if x["pos"] < p["pos"]]}
        reason = why_not(doc, who, trial, p["parent"], spec)
        if reason:
            problems.append((p["pos"], reason))
            continue
        for f in spec.get("fields") or []:
            if f.get("required") and p["data"].get(f["key"]) in (None, ""):
                problems.append((p["pos"], f"„{f['label']}“ fehlt."))
            if f.get("unique") and p["data"].get(f["key"]) not in (None, ""):
                v = str(p["data"][f["key"]])
                taken = unique_values(doc, aid, p["article"], f["key"])
                if v in taken:
                    problems.append((p["pos"], f"„{f['label']}“ {v} gibt es in diesem Konto schon."))
                elif (p["article"], f["key"], v) in seen:
                    problems.append((p["pos"], f"„{f['label']}“ {v} steht schon in Position "
                                               f"{seen[(p['article'], f['key'], v)]}."))
                seen[(p["article"], f["key"], v)] = p["pos"]
    return problems


def node_key(aid, number, pos):
    return f"{aid}/{number}/{pos}"


def plan(doc, cart, specs):
    """{Position: Endstatus nach dem Übernehmen} (§6 Nr. 2):

    - braucht ein Angebot (der Artikel oder eine Position darüber im selben
      Warenkorb) -> `configured`;
    - sonst beauftragt; ein Datenobjekt ist sofort übergeben, wenn sein
      Elternknoten es ist (oder im selben Schreiben wird), ein Ansprechpartner
      wartet auf die E-Mail (`in_work`), eine Leistung bleibt `ordered`, bis ihr
      Bündel zurückmeldet."""
    out = {}
    for p in cart["positions"]:            # Eltern stehen immer vor den Kindern
        spec = specs[p["article"]]
        if p["parent"].startswith("pos:"):
            up = out.get(p["parent"][4:])
            parent_quote, parent_done = up == "configured", up == "handed_over"
        else:
            parent_quote = False
            parent_done = (doc["nodes"].get(p["parent"]) or {}).get("status") == "handed_over"
        if spec.get("quote_required") or parent_quote:
            out[p["pos"]] = "configured"
        elif spec.get("route") == "service":
            out[p["pos"]] = "ordered"
        elif not parent_done:
            out[p["pos"]] = "ordered"
        else:
            out[p["pos"]] = "in_work" if spec.get("contact") else "handed_over"
    return out


def batch_ops(doc, aid, cart, specs, urn):
    """Die Operationen des einen Sammelschreibens (§7.2): je Position ein Upsert
    unter der Positionskennung, die Beziehung zum Kontext, bei Ansprechpartnern
    die Zuständigkeit mit Rolle (Annotation, D24), dann der Status."""
    ops, status = [], []
    target = plan(doc, cart, specs)
    for p in cart["positions"]:
        spec = specs[p["article"]]
        key = node_key(aid, cart["number"], p["pos"])
        if p["parent"].startswith("pos:"):
            rel = {"key": "stockPartOf", "target_key": node_key(aid, cart["number"], p["parent"][4:])}
        else:
            rel = {"key": "stockPartOf", "target": urn(p["parent"])}
        plain = {k: v for k, v in p["data"].items() if k != "email"}
        groups = {"bestand.node": {"attributes": {
            "stockArticle": spec["key"], "stockArticleVersion": spec["version"],
            "stockKey": f"{cart['number']}/{p['pos']}",
            "stockData": json.dumps(plain, ensure_ascii=False, sort_keys=True)},
            "relations": [rel]}}
        if spec.get("contact"):
            duty = dict(rel, key="stockResponsibleFor",
                        annotations={"stockRole": p["data"].get("rolle") or "responsible"})
            duty.pop("valid_from", None)
            groups["bestand.contact"] = {"attributes": {"stockEmail": p["data"].get("email", "")},
                                         "relations": [duty]}
        ops.append({"op": "upsert", "key": key, "type": "StockNode", "title": p["title"],
                    "groups": groups})
        to = target[p["pos"]]
        if to == "configured":
            continue                         # Anfangsstatus; wartet auf das Angebot
        status.append({"op": "status", "key": key, "to": "ordered", "reason": cart["number"]})
        if to != "ordered":
            status.append({"op": "status", "key": key, "to": to,
                           "reason": ("wartet auf die Bestätigung der E-Mail" if to == "in_work"
                                      else "Datenartikel")})
    return ops + status


def apply_result(doc, who, aid, cart, specs, results, at):
    """Trägt die erzeugten Knoten in den eigenen Speicher ein und schreibt den
    Auftrag (§7.3). `results` sind die Ergebnisse der Upserts in Reihenfolge."""
    ids = [r["id"] for r in results if r.get("op") == "upsert"]
    by_pos = {}
    target = plan(doc, cart, specs)
    order = {"number": cart["number"], "by": who.user, "by_id": who.user_id, "at": at,
             "positions": []}
    quoted = [p["pos"] for p in cart["positions"] if target[p["pos"]] == "configured"]
    if quoted:
        order["quote"] = {"state": "open", "positions": quoted, "lines": {}}
    for p, oid in zip(cart["positions"], ids):
        oid = oid.rsplit(":", 1)[-1]
        by_pos[p["pos"]] = oid
        spec = specs[p["article"]]
        parent = by_pos.get(p["parent"][4:]) if p["parent"].startswith("pos:") else p["parent"]
        doc.setdefault("nodes", {})[oid] = {
            "account": aid, "parent": parent, "article": p["article"], "version": p["version"],
            "status": target[p["pos"]], "title": p["title"],
            "pos": f"{cart['number']}/{p['pos']}",
            "data": {k: v for k, v in p["data"].items() if k != "email"},
            "contact": bool(spec.get("contact")), "user_id": None,
            "route": spec.get("route") or "instant", "queue": spec.get("queue") or "",
            "context_from": spec.get("context_from") or "handed_over",
            "email": p["data"].get("email") if spec.get("contact") else None}
        order["positions"].append(dict(p, object=oid, parent=parent))
    doc.setdefault("orders", {}).setdefault(aid, []).append(order)
    doc["carts"].pop(who.key(aid), None)
    log(doc, aid, who.user, f"Auftrag {order['number']} übernommen", order["number"])
    return order, by_pos


# ------------------------------------------------------------------ Protokoll
def log(doc, aid, by, what, ref=""):
    """Wer, wann, was (§10 Nr. 6) -- nur anhängen."""
    import time
    doc.setdefault("log", {}).setdefault(aid, []).append(
        {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "by": by, "what": what, "ref": ref})


# ------------------------------------------------------------------ Folgen
def descendants(doc, oid):
    out, todo = [], [oid]
    while todo:
        cur = todo.pop()
        kids = [k for k, n in doc.get("nodes", {}).items() if n.get("parent") == cur]
        out += kids
        todo += kids
    return out


def settle(doc, aid):
    """Was aus übergebenen Elternknoten folgt: beauftragte Datenobjekte darunter
    werden übergeben, Ansprechpartner gehen in die Einladung (`in_work`).
    Gibt [(Knoten, neuer Status)] zurück, Eltern vor Kindern; der Speicher ist
    schon geändert."""
    out = []
    changed = True
    while changed:
        changed = False
        for oid, n in doc.get("nodes", {}).items():
            if n.get("account") != aid or n.get("status") != "ordered" \
                    or n.get("route") == "service":
                continue
            par = doc["nodes"].get(n.get("parent")) or {}
            if par.get("status") == "handed_over":
                n["status"] = "in_work" if n.get("contact") else "handed_over"
                out.append((oid, n["status"]))
                changed = True
    return out


def due_bundles(doc, aid):
    """{(Auftrag, Eingang): [Knoten]} -- beauftragte Leistungen ohne Bündel,
    deren Elternknoten übergeben ist (§8.2: je Auftrag und Team)."""
    out = {}
    for oid, n in sorted(doc.get("nodes", {}).items(), key=lambda x: x[1].get("pos") or ""):
        if n.get("account") != aid or n.get("route") != "service" or n.get("bundle") \
                or n.get("status") != "ordered":
            continue
        if (doc["nodes"].get(n.get("parent")) or {}).get("status") != "handed_over":
            continue
        out.setdefault(((n.get("pos") or "/").split("/")[0], n.get("queue") or ""), []).append(oid)
    return out


def make_bundle(doc, aid, order_no, queue, oids, at):
    acc = doc["accounts"][aid]
    acc["bcounter"] = int(acc.get("bcounter") or 0) + 1
    b = {"number": f"B-{acc['bcounter']:06d}", "order": order_no, "queue": queue,
         "route": "service", "nodes": list(oids), "case": "", "state": "unsent", "at": at,
         "history": []}
    doc.setdefault("bundles", {}).setdefault(aid, []).append(b)
    for oid in oids:
        doc["nodes"][oid]["bundle"] = b["number"]
    return b


def bundle(doc, aid, number):
    return next((b for b in doc.get("bundles", {}).get(aid) or [] if b["number"] == number), None)


def case_event(doc, ev):
    """Ein Ereignis `app.vorgaenge.case.statuschanged.v1` (D15) auf das Bündel
    anwenden, für das der Vorgang eröffnet wurde. Gibt (Konto, [(Knoten,
    Status)], Satz) zurück, oder None, wenn es kein Bündel dieser App ist, das
    Ereignis schon da war oder der Vorgang nicht der des Bündels ist (§10
    Nr. 7: nur der Empfänger des Bündels meldet zurück)."""
    eid = str(ev.get("id") or "")
    seen = doc.setdefault("events_seen", [])
    if not eid or eid in seen or ev.get("type") != "app.vorgaenge.case.statuschanged.v1"             or ev.get("oaaporigin", "app:vorgaenge") != "app:vorgaenge":
        return None
    seen.append(eid)
    del seen[:-1000]
    data = ev.get("data") or {}
    obj = data.get("object") or {}
    if obj.get("kind") != "bundle" or "/" not in str(obj.get("id") or ""):
        return None
    aid, number = str(obj["id"]).split("/", 1)
    b = bundle(doc, aid, number)
    if b is None or not b.get("case") or b["case"] != data.get("case"):
        return None
    to = str(data.get("to") or "")
    b["history"].append({"at": str(ev.get("time") or "")[:19], "case_status": to})
    changes = []
    if to in CASE_DONE and b["state"] == "done":
        return aid, [], f"Bündel {number}: schon erledigt (Vorgang {b['case']}, {to})."
    if to in CASE_DONE:
        b["state"] = "done"
        for oid in b["nodes"]:
            n = doc["nodes"].get(oid) or {}
            if n.get("status") in ("ordered", "in_work"):
                n["status"] = "handed_over"
                changes.append((oid, "handed_over"))
        changes += settle(doc, aid)
        note = f"Bündel {number}: erledigt (Vorgang {b['case']})."
    elif to in CASE_FAILED:
        b["state"] = "failed"
        note = f"Bündel {number}: der Vorgang {b['case']} wurde abgelehnt."
    else:
        if b["state"] in ("sent", "failed"):
            b["state"] = "in_work"
        for oid in b["nodes"]:
            n = doc["nodes"].get(oid) or {}
            if n.get("status") == "ordered":
                n["status"] = "in_work"
                changes.append((oid, "in_work"))
        note = f"Bündel {number}: in Arbeit (Vorgang {b['case']}, {to})."
    log(doc, aid, "vorgaenge", note, number)
    return aid, changes, note


# ------------------------------------------------------------------ Angebot (§6)
def order_of(doc, aid, number):
    return next((o for o in doc.get("orders", {}).get(aid) or [] if o["number"] == number), None)


def quote_nodes(doc, order):
    """{Position: Knoten} der Positionen, die das Angebot betrifft."""
    by = {p["pos"]: p.get("object") for p in order["positions"]}
    return {pos: by.get(pos) for pos in (order.get("quote") or {}).get("positions") or []}


def issue_quote(doc, who, aid, number, lines, days, today):
    """Der Dienstleister gibt das Angebot ab: je Position Preis und geplanter
    Termin, oder abgelehnt mit Grund. Abgelehnte Positionen und was im Auftrag
    darunter hängt werden storniert, die anderen `offered`. Gibt [(Knoten,
    Status)] zurück; wirft Refused."""
    import datetime
    if not who.provider:
        raise Refused("Ein Angebot gibt nur der Dienstleister ab.")
    order = order_of(doc, aid, number)
    q = (order or {}).get("quote")
    if not q or q.get("state") != "open":
        raise Refused("Für diesen Auftrag wartet kein Angebot.")
    nodes = quote_nodes(doc, order)
    live = {pos: oid for pos, oid in nodes.items()
            if (doc["nodes"].get(oid) or {}).get("status") == "configured"}
    if not live:
        raise Refused("Alle Positionen sind schon storniert.")
    clean = {}
    for pos in live:
        ln = lines.get(pos) or {}
        reject = str(ln.get("reject") or "").strip()
        price = str(ln.get("price") or "").strip().replace(",", ".")
        date = str(ln.get("date") or "").strip()
        if reject:
            clean[pos] = {"reject": reject[:300]}
            continue
        try:
            if float(price) < 0:
                raise ValueError
        except ValueError:
            raise Refused(f"Position {pos}: ein Preis (Zahl) oder ein Grund für die Ablehnung.") from None
        clean[pos] = {"price": f"{float(price):.2f}", "date": date[:10]}
    try:
        days = max(1, min(int(days or QUOTE_DAYS), 90))
    except ValueError:
        raise Refused("Gültigkeit in Tagen: eine Zahl von 1 bis 90.") from None
    changes = []
    gone = set()
    for pos, ln in clean.items():
        if "reject" in ln:
            for oid in [live[pos]] + descendants(doc, live[pos]):
                if doc["nodes"][oid].get("status") in NOT_YET and oid not in gone:
                    gone.add(oid)
                    doc["nodes"][oid]["status"] = "cancelled"
                    changes.append((oid, "cancelled"))
    for pos, ln in clean.items():
        oid = live[pos]
        if "reject" not in ln and oid not in gone:
            doc["nodes"][oid]["status"] = "offered"
            if ln.get("date"):
                doc["nodes"][oid]["planned_for"] = ln["date"]
            changes.append((oid, "offered"))
    q["lines"] = clean
    q["by"], q["at"] = who.user, today.isoformat()
    q["valid_until"] = (today + datetime.timedelta(days=days)).isoformat()
    q["state"] = "offered" if any(s == "offered" for _o, s in changes) else "rejected"
    total = sum(float(ln["price"]) for ln in clean.values() if "price" in ln)
    q["total"] = f"{total:.2f}"
    log(doc, aid, who.user, f"Angebot zu {number} abgegeben ({q['state']}, {q['total']} EUR)", number)
    return changes


def can_decide(doc, who, aid, order):
    """§9.2: die Kontoverwaltung, oder wer den Auftrag übernommen hat."""
    if who.provider or who.account != aid:
        return False
    return is_account_admin(doc, who, aid) or (bool(who.user_id) and order.get("by_id") == who.user_id)


def decide_quote(doc, who, aid, number, accept, today):
    """Der Kunde nimmt das Angebot als Ganzes an oder lehnt ab (D19). Gibt
    [(Knoten, Status)] zurück, Folgen (settle) eingeschlossen."""
    order = order_of(doc, aid, number)
    q = (order or {}).get("quote")
    if not q or q.get("state") != "offered" or not can_decide(doc, who, aid, order):
        raise Refused("Dieses Angebot können Sie nicht entscheiden.")
    if q.get("valid_until") and today.isoformat() > q["valid_until"]:
        raise Refused("Das Angebot ist abgelaufen.")
    changes = []
    for _pos, oid in quote_nodes(doc, order).items():
        n = doc["nodes"].get(oid) or {}
        if n.get("status") != "offered":
            continue
        if accept:
            n["status"] = "ordered"
            changes.append((oid, "ordered"))
        else:
            for k in [oid] + descendants(doc, oid):
                if doc["nodes"][k].get("status") in NOT_YET:
                    doc["nodes"][k]["status"] = "cancelled"
                    changes.append((k, "cancelled"))
    if accept:
        changes += settle(doc, aid)
    q["state"] = "accepted" if accept else "declined"
    q["decided_by"], q["decided_at"] = who.user, today.isoformat()
    log(doc, aid, who.user, f"Angebot zu {number} {'angenommen' if accept else 'abgelehnt'}", number)
    return changes


def expire_quotes(doc, aid, today):
    """§6 Nr. 5: nach Ablauf werden die angebotenen Positionen storniert."""
    changes = []
    for order in doc.get("orders", {}).get(aid) or []:
        q = order.get("quote") or {}
        if q.get("state") != "offered" or not q.get("valid_until") \
                or today.isoformat() <= q["valid_until"]:
            continue
        for _pos, oid in quote_nodes(doc, order).items():
            for k in [oid] + descendants(doc, oid):
                if doc["nodes"].get(k, {}).get("status") in NOT_YET:
                    doc["nodes"][k]["status"] = "cancelled"
                    changes.append((k, "cancelled"))
        q["state"] = "expired"
        log(doc, aid, "bestand", f"Angebot zu {order['number']} abgelaufen", order["number"])
    return changes


# ------------------------------------------------------------------ Sperren, Storno (§5.4)
def set_lock(doc, who, aid, oid, on, at):
    node = doc["nodes"].get(oid)
    if node is None or node.get("account") != aid or "lock" not in rights_at(doc, who, oid):
        raise Refused("Sie sind für diesen Knoten nicht zuständig.")
    if node.get("article") == ACCOUNT and not who.provider and not is_account_admin(doc, who, aid):
        raise Refused("Das Konto sperrt nur die Kontoverwaltung.")
    if on:
        if node.get("locked"):
            raise Refused("Der Knoten ist schon gesperrt.")
        node["locked"] = {"by": who.user, "at": at}
    else:
        if not node.get("locked"):
            raise Refused("Der Knoten ist nicht gesperrt.")
        node.pop("locked")
    log(doc, aid, who.user, f"{'gesperrt' if on else 'entsperrt'}: {node.get('title')}", oid)


def cancel(doc, who, aid, oid, reason, at):
    """§5.4 Nr. 3. Bis `offered` storniert der Kunde selbst (mit allem, was
    darunter noch nicht übergeben ist); ab `ordered` ist es eine Bitte an den
    Dienstleister. Gibt ([(Knoten, Status)], Satz) zurück."""
    node = doc["nodes"].get(oid)
    if node is None or node.get("account") != aid or "order" not in rights_at(doc, who, oid):
        raise Refused("Sie sind für diesen Knoten nicht zuständig.")
    s = node.get("status")
    if s in FREE_CANCEL:
        changes = []
        for k in [oid] + descendants(doc, oid):
            if doc["nodes"][k].get("status") in NOT_YET:
                doc["nodes"][k]["status"] = "cancelled"
                changes.append((k, "cancelled"))
        log(doc, aid, who.user, f"storniert: {node.get('title')}", oid)
        close_empty_quotes(doc, aid)
        return changes, f"„{node.get('title')}“ ist storniert."
    if s in ASK_CANCEL:
        if node.get("cancel_request"):
            raise Refused("Um Storno ist schon gebeten.")
        node["cancel_request"] = {"by": who.user, "at": at, "reason": (reason or "").strip()[:300]}
        log(doc, aid, who.user, f"um Storno gebeten: {node.get('title')}", oid)
        return [], "Um Storno gebeten; der Dienstleister entscheidet."
    raise Refused("Übergebenes wird mit einem Rückbau-Artikel beendet, nicht storniert.")


def decide_cancel(doc, who, aid, oid, yes, at):
    node = doc["nodes"].get(oid)
    if not who.provider or node is None or node.get("account") != aid \
            or not node.get("cancel_request"):
        raise Refused("Hier wartet keine Bitte um Storno.")
    req = node.pop("cancel_request")
    changes = []
    if yes and node.get("status") in ASK_CANCEL:
        for k in [oid] + descendants(doc, oid):
            if doc["nodes"][k].get("status") in NOT_YET:
                doc["nodes"][k]["status"] = "cancelled"
                changes.append((k, "cancelled"))
    else:
        node["cancel_refused"] = dict(req, decided_by=who.user, decided_at=at)
    log(doc, aid, who.user, f"Storno {'angenommen' if yes else 'abgelehnt'}: {node.get('title')}", oid)
    close_empty_quotes(doc, aid)
    return changes


def close_empty_quotes(doc, aid):
    """Ein Angebot, von dem nichts mehr übrig ist, wartet nicht mehr."""
    for order in doc.get("orders", {}).get(aid) or []:
        q = order.get("quote") or {}
        if q.get("state") not in ("open", "offered"):
            continue
        if not any((doc["nodes"].get(oid) or {}).get("status") in ("configured", "offered")
                   for oid in quote_nodes(doc, order).values()):
            q["state"] = "cancelled"
