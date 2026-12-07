"""Die Regeln von bestand ohne Ein- und Ausgabe (RFC-0123 §4-§7, §9, §10) --
von der App und den Tests benutzt.

Der Speicher (`doc`) ist ein dict:

    accounts  {aid: {title, root, counter}}
    nodes     {oid: {account, parent, article, version, status, title, pos,
                     data, contact, user_id}}
    people    {user_id: {account, node}}
    carts     {"<user>|<aid>": {number, positions: [{pos, article, version,
                                 parent, data, title}]}}
    orders    {aid: [{number, by, at, positions: [...]}]}

`parent` einer Warenkorbposition ist eine Objektkennung des Bestands oder
"pos:<Position>" desselben Warenkorbs (D11). Ein Knoten ist Kontext, wenn sein
Status `handed_over` erreicht hat und nicht abgebaut wird (§5.2); gesperrt
gibt es erst mit Stufe 2.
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
CONTEXT_STATUS = {"handed_over"}             # context_from aller Datenartikel (§5.2)
NOT_YET = {"configured", "offered", "ordered", "in_work"}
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


def is_context(node):
    return node.get("status") in CONTEXT_STATUS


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
    if not str(parent).startswith("pos:") and not is_context(doc["nodes"][parent]):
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


def batch_ops(doc, aid, cart, specs, urn):
    """Die Operationen des einen Sammelschreibens (§7.2): je Position ein Upsert
    unter der Positionskennung, die Beziehung zum Kontext, bei Ansprechpartnern
    die Zuständigkeit mit Rolle (Annotation, D24), dann der Status."""
    ops, status = [], []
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
        status.append({"op": "status", "key": key, "to": "ordered", "reason": cart["number"]})
        status.append({"op": "status", "key": key,
                       "to": "in_work" if spec.get("contact") else "handed_over",
                       "reason": ("wartet auf die Bestätigung der E-Mail" if spec.get("contact")
                                  else "Datenartikel")})
    return ops + status


def apply_result(doc, who, aid, cart, specs, results, at):
    """Trägt die erzeugten Knoten in den eigenen Speicher ein und schreibt den
    Auftrag (§7.3). `results` sind die Ergebnisse der Upserts in Reihenfolge."""
    ids = [r["id"] for r in results if r.get("op") == "upsert"]
    by_pos = {}
    order = {"number": cart["number"], "by": who.user, "at": at, "positions": []}
    for p, oid in zip(cart["positions"], ids):
        oid = oid.rsplit(":", 1)[-1]
        by_pos[p["pos"]] = oid
        spec = specs[p["article"]]
        parent = by_pos.get(p["parent"][4:]) if p["parent"].startswith("pos:") else p["parent"]
        doc.setdefault("nodes", {})[oid] = {
            "account": aid, "parent": parent, "article": p["article"], "version": p["version"],
            "status": "in_work" if spec.get("contact") else "handed_over", "title": p["title"],
            "pos": f"{cart['number']}/{p['pos']}",
            "data": {k: v for k, v in p["data"].items() if k != "email"},
            "contact": bool(spec.get("contact")), "user_id": None}
        order["positions"].append(dict(p, object=oid, parent=parent))
    doc.setdefault("orders", {}).setdefault(aid, []).append(order)
    doc["carts"].pop(who.key(aid), None)
    return order, by_pos
