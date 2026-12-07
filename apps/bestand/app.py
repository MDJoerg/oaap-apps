"""Bestand -- Kunden bauen ihren Bestand, indem sie hineinbestellen (RFC-0123 §4-§9,
Stufen 1 und 2).

Drei Spalten: links der Bestand des Kontos, so weit die Person zuständig ist;
in der Mitte der gewählte Knoten mit seinen Kindern und den neuen Positionen
des Warenkorbs; rechts die Artikel, die unter dem gewählten Kontext bestellt
werden können, mit dem Grund bei den anderen. „Übernehmen“ prüft alles (§7.1)
und schreibt alle Positionen in EINEM Sammelschreiben in den Zwilling (§7.2);
die Positionskennung ist der Schlüssel des Objekts.

Wer hier arbeitet:
- der Dienstleister (Rollen admin, keyuser, tenant_admin): legt Konten an und
  arbeitet in jedem Konto, ohne Zuständigkeit (D20);
- Ansprechpartner der Kunden (Rolle partner, RFC-0126): eingeladen über die
  Plattform, mit Zuständigkeiten als Beziehung im Zwilling (D13, D24), die
  diese App bei jeder Anfrage prüft (§9.4, §10).

Die Artikel liest bestand aus dem Zwilling (StockArticle der App sortiment).
Der eigene Speicher (/data/bestand.json) hält Konten, Warenkörbe, Aufträge
und je erzeugtem Knoten Artikel, Eltern und Status -- bestand ist in Stufe 1
der einzige, der diese Knoten schreibt.

Stufe 2: Positionen, die ein Angebot brauchen, bleiben „konfiguriert“, bis der
Dienstleister es abgibt und der Kunde es als Ganzes annimmt (§6, D19).
Sperren und Storno (§5.4). Eine Leistung geht als Bündel an einen Vorgang
(`/platform/cases/submit`, §8.4); dessen Status kommt als adressiertes Ereignis
an `/oaap/events` zurück (D15, RFC-0127), signiert mit OAAP_EVENTS_SECRET, und
wird über den Feed nachgelesen, falls ein Push fehlte.
"""
import datetime
import hashlib
import hmac
import html
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote_plus, urlparse

import appframe as af
import mcpdoor
import stock as st
import twinv1 as tw

APP_NAME = "Bestand"
APP_ID = "bestand"
VERSION = "0.3.1"
PORT = 8000
DATA_DIR = os.environ.get("BESTAND_DATA_DIR", "/data")
STORE = os.path.join(DATA_DIR, "bestand.json")
PEOPLE_URL = os.environ.get("OAAP_PEOPLE_URL", "").rstrip("/")
PEOPLE_KEY = os.environ.get("OAAP_PEOPLE_KEY", "")
CASES_URL = os.environ.get("OAAP_CASES_URL", "")
CASES_KEY = os.environ.get("OAAP_CASES_KEY", "")
EVENTS_URL = os.environ.get("OAAP_EVENTS_URL", "").rstrip("/")
EVENTS_KEY = os.environ.get("OAAP_EVENTS_KEY", "")
EVENTS_SECRET = os.environ.get("OAAP_EVENTS_SECRET", "")
FEED_EVERY = 120
ARTICLE_TYPE = "StockArticle"

esc = html.escape
LOCK = threading.RLock()
STATUS_KIND = {"handed_over": "ok", "in_work": "info", "ordered": "info", "configured": "warn",
               "offered": "warn", "dismantling": "warn", "dismantled": "", "cancelled": ""}


# ------------------------------------------------------------------ Speicher
def load():
    try:
        with open(STORE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"accounts": {}, "nodes": {}, "people": {}, "carts": {}, "orders": {}}


def save(doc):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, STORE)


# ------------------------------------------------------------------ Artikel
_specs = {"at": 0, "specs": {}}


def specs(fresh=False):
    """{Artikelkennung: Beschreibung} der bestellbaren Artikel aus dem Zwilling,
    30 Sekunden zwischengespeichert; beim Übernehmen immer frisch."""
    if not fresh and time.time() - _specs["at"] < 30:
        return _specs["specs"]
    out = {}
    for o in tw.objects(ARTICLE_TYPE, fields=("sortiment.article",)):
        a = tw.attrs(o, "sortiment.article")
        if a.get("articleState") != "released":
            continue
        try:
            sp = json.loads(a.get("articleSpec") or "{}")
        except ValueError:
            continue
        if sp.get("key") and sp.get("class") in ("B", "C"):
            out[sp["key"]] = sp
    _specs.update(at=time.time(), specs=out)
    return out


# ------------------------------------------------------------------ Personen
class PeopleError(Exception):
    pass


def people(method, path, body=None):
    """Die Tür der Plattform für eingeladene Personen (RFC-0126)."""
    if not (PEOPLE_URL and PEOPLE_KEY):
        raise PeopleError("Diese Instanz darf keine Personen einladen (Manifest people.invite "
                          "oder der Schalter des Mandanten fehlt).")
    req = urllib.request.Request(PEOPLE_URL + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {PEOPLE_KEY}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read()).get("error") or e.reason
        except ValueError:
            why = e.reason
        raise PeopleError(f"{e.code}: {why}") from None
    except urllib.error.URLError as e:
        raise PeopleError(str(e.reason)) from None


def invite(doc, oid, name, email):
    """Lädt einen Ansprechpartner ein; ref ist seine Objektkennung."""
    res = people("POST", "/invite", {"email": email, "name": name, "language": "de", "ref": oid})
    uid = res.get("user_id")
    if uid:
        doc["nodes"][oid]["user_id"] = uid
        doc.setdefault("people", {})[uid] = {"account": doc["nodes"][oid]["account"], "node": oid}
    return res


def refresh_contacts(doc, aid):
    """Ansprechpartner, deren E-Mail inzwischen bestätigt ist, werden übergeben."""
    changed = False
    for oid, n in doc.get("nodes", {}).items():
        if n.get("account") != aid or not n.get("contact") or n.get("status") != "in_work" \
                or not n.get("user_id"):
            continue
        try:
            p = people("GET", "/" + urllib.parse.quote(n["user_id"]))
        except PeopleError:
            continue
        if p.get("status") == "active":
            try:
                tw.status(oid, "handed_over", "E-Mail bestätigt")
            except tw.TwinError:
                continue
            n["status"] = "handed_over"
            changed = True
    return changed


# ------------------------------------------------------------------ Status schreiben
def node_key(aid, n):
    return f"{aid}/{n['pos']}" if n.get("pos") else f"{aid}/root"


def today():
    return datetime.date.today()


def write_changes(doc, aid, changes, purpose):
    """Schreibt [(Knoten, neuer Status)] in EINEM Sammelschreiben in den Zwilling,
    dazu die Termine der Gruppe bestand.lifecycle (§5.1). Der eigene Speicher
    ist schon geändert; gespeichert wird erst nach Erfolg (wirft TwinError)."""
    if not changes:
        return
    ops, dates = [], []
    for oid, to in changes:
        n = doc["nodes"][oid]
        reason = purpose
        ops.append({"op": "status", "key": node_key(aid, n), "to": to, "reason": reason[:200]})
        life = {}
        if to == "offered" and n.get("planned_for"):
            life["stockPlannedFor"] = n["planned_for"]
        if to == "handed_over":
            n["handed_over_at"] = today().isoformat()
            life["stockHandedOverAt"] = n["handed_over_at"]
        if life:
            dates.append({"op": "upsert", "key": node_key(aid, n), "type": "StockNode",
                          "title": n.get("title") or "", "groups": {"bestand.lifecycle": {"attributes": life}}})
    stamp = time.strftime("%Y%m%dT%H%M%S") + f"-{secrets.token_hex(2)}"
    slug = "".join(c if c.isascii() and (c.isalnum() or c in ".:-") else "-" for c in purpose[:24])
    tw.batch(f"{aid}-{slug}-{stamp}", dates + ops)


def path_titles(doc, oid):
    return " / ".join(doc["nodes"][k].get("title") or "" for k in reversed(st.path_up(doc, oid)))


def case_submit(body):
    if not (CASES_URL and CASES_KEY):
        raise PeopleError("Diese Instanz darf keine Vorgänge eröffnen (Manifest cases.submit).")
    req = urllib.request.Request(CASES_URL, method="POST", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {CASES_KEY}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read()).get("error") or e.reason
        except ValueError:
            why = e.reason
        raise PeopleError(f"{e.code}: {why}") from None
    except urllib.error.URLError as e:
        raise PeopleError(str(e.reason)) from None


_queues = {"at": 0, "ids": None}


def case_queues():
    """Die Eingänge von `vorgaenge` (vorgaenge 0.25.0: GET an der eigenen Tür),
    5 Minuten zwischengespeichert; None, wenn sie nicht lesbar sind."""
    if time.time() - _queues["at"] < 300:
        return _queues["ids"]
    ids = None
    if CASES_URL and CASES_KEY:
        req = urllib.request.Request(CASES_URL, headers={"Authorization": f"Bearer {CASES_KEY}"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                ids = {q["id"]: q.get("title") or q["id"] for q in json.loads(r.read()).get("queues") or []}
        except (urllib.error.URLError, ValueError, OSError, KeyError, TypeError):
            ids = None
    _queues.update(at=time.time(), ids=ids)
    return ids


def queue_problems(sp):
    """[(Artikel, Eingang)] der Leistungen, deren Eingang es in den Vorgängen
    nicht gibt (RFC-0123 §12.8, Befund) -- leer, wenn nicht prüfbar."""
    ids = case_queues()
    if ids is None:
        return []
    return [(x.get("title") or k, x.get("queue") or "") for k, x in sorted(sp.items())
            if x.get("route") == "service" and (x.get("queue") or "eingang") not in ids]


def send_bundle(doc, aid, b, sp):
    """Eröffnet den Vorgang eines Bündels (§8.3 Satz 1, §8.4): Positionen mit
    Kennung, Artikel, Angaben, Kontextpfad und Termin; ein Verweis führt hierher."""
    acc = doc["accounts"][aid]
    site = doc.get("site") or ""
    lines = [f"Bündel {b['number']} aus Auftrag {b['order']} für {acc['title']}.", ""]
    for oid in b["nodes"]:
        n = doc["nodes"][oid]
        art = (sp.get(n.get("article")) or {}).get("title") or n.get("article")
        lines.append(f"- {n.get('pos')}: {art} -- {n.get('title')}")
        lines.append(f"  unter: {path_titles(doc, n.get('parent'))}")
        for k, v in (n.get("data") or {}).items():
            lines.append(f"  {k}: {v}")
        if n.get("planned_for"):
            lines.append(f"  geplant: {n['planned_for']}")
        if site:
            lines.append(f"  {site}/konto?id={aid}&focus={oid}")
    lines += ["", "Status dieses Vorgangs meldet sich in Bestand zurück: in Arbeit, "
              "beantwortet/geschlossen = erledigt, abgelehnt = nicht erledigt."]
    try:
        res = case_submit({"kind": "internal", "queue": b["queue"] or "eingang",
                           "title": f"{acc['title']}: {b['number']} ({len(b['nodes'])} Position(en))",
                           "body": "\n".join(lines),
                           "object": {"kind": "bundle", "id": f"{aid}/{b['number']}"}})
        b["case"], b["state"] = res.get("number") or "", "sent"
        b.pop("error", None)
        st.log(doc, aid, "bestand", f"Bündel {b['number']} an Vorgang {b['case']}", b["number"])
        if res.get("queue_fallback"):
            b["warning"] = (f"Den Eingang „{res.get('queue_asked')}“ gibt es in den Vorgängen nicht; "
                            f"der Vorgang liegt in „{res.get('queue')}“.")
            st.log(doc, aid, "bestand", f"Bündel {b['number']}: {b['warning']}", b["number"])
            return f"Bündel {b['number']} ist als Vorgang {b['case']} unterwegs. {b['warning']}"
        return f"Bündel {b['number']} ist als Vorgang {b['case']} unterwegs."
    except PeopleError as exc:
        b["state"], b["error"] = "unsent", str(exc)
        return f"Bündel {b['number']} ging nicht hinaus: {exc}"


def send_due(doc, aid):
    """Bildet die fälligen Bündel und schickt sie; gibt die Sätze zurück."""
    notes = []
    due = st.due_bundles(doc, aid)
    if not due:
        return notes
    try:
        sp = specs()
    except tw.TwinError:
        sp = {}
    for (order_no, queue), oids in due.items():
        b = st.make_bundle(doc, aid, order_no, queue, oids, now())
        notes.append(send_bundle(doc, aid, b, sp))
    return notes


def take_event(ev):
    """Ein Ereignis aus Push oder Feed; True, wenn es verarbeitet ist (auch
    wenn es nichts zu tun gab), False, wenn der Zwilling nicht schrieb."""
    with LOCK:
        doc = load()
        res = st.case_event(doc, ev)
        if res is None:
            save(doc)                  # gesehen ist gesehen
            return True
        aid, changes, note = res
        try:
            write_changes(doc, aid, changes, f"Vorgang {(ev.get('data') or {}).get('case')}")
        except tw.TwinError as exc:
            sys.stdout.write(f"event {ev.get('id')}: twin refused: {exc.sentence()}\n")
            return False
        send_due(doc, aid)
        save(doc)
        sys.stdout.write(f"event {ev.get('id')}: {note}\n")
        return True


def events_feed_once():
    """Liest die adressierten Ereignisse nach, die ein Push nicht brachte
    (RFC-0127 §7: der Feed hinter dem Push)."""
    if not (EVENTS_URL and EVENTS_KEY):
        return
    with LOCK:
        since = load().get("events_cursor") or ""
    url = EVENTS_URL + "/feed" + (f"?since={urllib.parse.quote(since)}" if since else "")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {EVENTS_KEY}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            page = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if e.code == 400 and since:
            with LOCK:
                doc = load()
                doc["events_cursor"] = ""
                save(doc)
        return
    except (urllib.error.URLError, ValueError, OSError):
        return
    for ev in page.get("events") or []:
        if not take_event(ev):
            return                     # später noch einmal ab hier
        with LOCK:
            doc = load()
            doc["events_cursor"] = ev.get("id") or since
            save(doc)


def feed_loop():
    while True:
        try:
            events_feed_once()
        except Exception as exc:      # noqa: BLE001 -- der Faden soll weiterlaufen
            sys.stdout.write(f"feed: {exc}\n")
        time.sleep(FEED_EVERY)


def verify_push(header, body):
    try:
        parts = dict(x.split("=", 1) for x in (header or "").split(","))
        ts = int(parts["t"])
    except (ValueError, KeyError):
        return False
    if abs(time.time() - ts) > 300 or not EVENTS_SECRET:
        return False
    mac = hmac.new(EVENTS_SECRET.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(mac, parts.get("v1", ""))


# ------------------------------------------------------------------ wer fragt
def duties_of(node_oid):
    """[(Knoten, Rolle)] des Ansprechpartners -- die Wahrheit liegt im Zwilling (D13)."""
    o = tw.obj(node_oid) or {}
    out = []
    for r in tw.relations(o, "bestand.contact"):
        if r.get("key") == "stockResponsibleFor":
            out.append((tw.bare(r.get("target")),
                        (r.get("annotations") or {}).get("stockRole") or "responsible"))
    return out


def who_from(headers, doc):
    user = headers.get("X-OAAP-User", "")
    uid = headers.get("X-OAAP-User-Id", "")
    roles = {r.strip() for r in headers.get("X-OAAP-Roles", "").split(",") if r.strip()}
    w = st.Who(user, uid, roles)
    if not w.provider and uid in doc.get("people", {}):
        rec = doc["people"][uid]
        w.account, w.node = rec["account"], rec["node"]
        node = doc["nodes"].get(rec["node"])
        if node and node.get("status") == "in_work":
            # wer sich anmeldet, hat die E-Mail bestätigt
            try:
                tw.status(rec["node"], "handed_over", "erste Anmeldung")
                node["status"] = "handed_over"
                save(doc)
            except tw.TwinError:
                pass
        w.duties = duties_of(rec["node"])
    return w


# ------------------------------------------------------------------ Optik
STYLE = (".be-cols{display:grid;grid-template-columns:minmax(220px,1fr) minmax(260px,1.3fr) "
         "minmax(260px,1.3fr);gap:16px;align-items:start}"
         "@media(max-width:900px){.be-cols{grid-template-columns:1fr}}"
         ".be-tree ul{list-style:none;margin:0;padding-left:16px}.be-tree>ul{padding-left:0}"
         ".be-tree li{margin:4px 0}.be-cur{font-weight:600}.be-new{font-style:italic}"
         ".be-art{border-top:1px solid var(--oaap-border,#ddd);padding:8px 0}"
         ".be-art summary{cursor:pointer}.be-no{opacity:.75}")


def render(title, body, obj=None):
    return af.page(title, body, app=APP_NAME, version=VERSION, product=APP_ID, obj=obj,
                   obj_title=title if obj else None, style=STYLE)


def status_badge(s):
    return af.badge(st.STATUS_TEXT.get(s, s), STATUS_KIND.get(s, ""))


def node_mark(n):
    """Die Arten im linken Baum (§5.3) -- Zeichen und Text, nie nur Farbe."""
    s = n.get("status")
    out = status_badge(s)
    if s in st.NOT_YET and not st.reached(s, n.get("context_from")):
        out += " <span class='oaap-minor'>(noch kein Kontext)</span>"
    if n.get("locked"):
        out += " " + af.badge("🔒 gesperrt", "warn")
    if n.get("cancel_request"):
        out += " " + af.badge("Storno erbeten", "warn")
    return out


def tree_html(doc, who, aid, roots, focus, depth=0):
    if not roots or depth > 12:
        return ""
    items = []
    for oid in roots:
        n = doc["nodes"].get(oid)
        if not n or "see" not in st.rights_at(doc, who, oid):
            continue
        cur = " be-cur" if oid == focus else ""
        items.append(f'<li><a class="{cur.strip()}" href="?id={esc(aid)}&amp;focus={esc(oid)}">'
                     f'{esc(n.get("title") or "")}</a> {node_mark(n)}'
                     f'{tree_html(doc, who, aid, st.children(doc, oid), focus, depth + 1)}</li>')
    return "<ul>" + "".join(items) + "</ul>" if items else ""


# ------------------------------------------------------------------ Seiten
def page_home(doc, who, notice=""):
    accs = doc.get("accounts", {})
    if not who.provider:
        return None
    def todo(a):
        quotes = sum(1 for o in doc.get("orders", {}).get(a) or []
                     if (o.get("quote") or {}).get("state") == "open")
        asks = sum(1 for n in doc["nodes"].values() if n.get("account") == a and n.get("cancel_request"))
        unsent = sum(1 for b in doc.get("bundles", {}).get(a) or [] if b.get("state") in ("unsent", "failed"))
        parts = ([f"{quotes} Angebot(e)"] if quotes else []) + ([f"{asks} Storno-Bitte(n)"] if asks else []) \
            + ([f"{unsent} Bündel klemmt"] if unsent else [])
        return af.badge(", ".join(parts), "warn") if parts else "–"
    rows = "".join(
        f'<tr><td><a href="konto?id={esc(a)}">{esc(v["title"])}</a></td>'
        f'<td class="oaap-minor">{sum(1 for n in doc["nodes"].values() if n.get("account") == a)}</td>'
        f'<td class="oaap-minor">{len(doc.get("orders", {}).get(a) or [])}</td><td>{todo(a)}</td></tr>'
        for a, v in sorted(accs.items(), key=lambda x: x[1]["title"].lower()))
    table = af.table("<tr><th>Konto</th><th>Knoten</th><th>Aufträge</th><th>Zu tun</th></tr>", rows,
                     "Noch keine Konten. Unten legen Sie das erste an.")
    form = ('<form class="oaap-form" method="post" action="konto-neu">'
            '<label>Name des Kunden<input type="text" name="title" required></label>'
            '<label>Erster Ansprechpartner (Name)<input type="text" name="name" required></label>'
            '<label>Seine E-Mail<input type="email" name="email" required></label>'
            '<p class="oaap-muted">Der Ansprechpartner bekommt eine Einladung und die Rolle '
            'Kontoverwaltung für das ganze Konto.</p>'
            '<div><button type="submit" class="primary">Konto anlegen</button></div></form>')
    try:
        probs = queue_problems(specs())
    except tw.TwinError:
        probs = []
    warn = ""
    if probs:
        have = ", ".join(sorted(case_queues() or {}))
        warn = af.card("Eingang fehlt in den Vorgängen", "<ul>" + "".join(
            f"<li>„{esc(t)}“ schickt seine Bündel an den Eingang „{esc(q or 'eingang')}“, den es in den "
            "Vorgängen nicht gibt. Sie landen sonst in „eingang“.</li>" for t, q in probs)
            + f"</ul><p class='oaap-muted'>Vorhanden: {esc(have)}. Legen Sie den Eingang in den Vorgängen an "
            "oder ändern Sie ihn am Artikel im Sortiment.</p>", "oaap-warn")
    return render("Konten", af.pagehead("Konten") + af.msg(notice) + warn + af.card("", table)
                  + af.card("Neues Konto", form))


def position_form(aid, ctx, spec, focus):
    fields = []
    for f in spec.get("fields") or []:
        req = " required" if f.get("required") else ""
        name = "f_" + f["key"]
        if f["type"] == "choice":
            opts = "".join(f'<option value="{esc(v)}">{esc(st.ROLE_TEXT.get(v, v))}</option>'
                           for v in f.get("values") or [])
            inp = f'<select name="{esc(name)}"{req}>{opts}</select>'
        else:
            typ = {"email": "email", "int": "number", "date": "date"}.get(f["type"], "text")
            inp = f'<input type="{typ}" name="{esc(name)}"{req}>'
        fields.append(f'<label>{esc(f["label"])}{" *" if req else ""}{inp}</label>')
    return (f'<form class="oaap-form" method="post" action="position">'
            f'<input type="hidden" name="id" value="{esc(aid)}">'
            f'<input type="hidden" name="ctx" value="{esc(ctx)}">'
            f'<input type="hidden" name="focus" value="{esc(focus)}">'
            f'<input type="hidden" name="article" value="{esc(spec["key"])}">'
            + "".join(fields)
            + '<div><button type="submit">In den Warenkorb</button></div></form>')


def page_account(doc, who, aid, focus, ctx, notice="", error="", problems=()):
    acc = doc["accounts"][aid]
    roots = st.visible_roots(doc, who, aid)
    if not roots:
        return None
    if focus not in doc["nodes"] or "see" not in st.rights_at(doc, who, focus):
        focus = roots[0]
    cart = st.cart_of(doc, who, aid)
    ctx = ctx or focus
    try:
        sp = specs()
        sp_err = ""
    except tw.TwinError as exc:
        sp, sp_err = {}, f"Die Artikel sind gerade nicht lesbar ({exc.sentence()})."
    left = af.card("Bestand", '<div class="be-tree">' + tree_html(doc, who, aid, roots, focus) + "</div>")

    # Mitte: Fokus, Kinder, Warenkorb darunter
    n = doc["nodes"][focus]
    data = n.get("data") or {}
    art = sp.get(n.get("article")) or {}
    labels = {f["key"]: f["label"] for f in art.get("fields") or []}
    pairs = [("Art", esc(art.get("title") or ("Konto" if n.get("article") == st.ACCOUNT else n.get("article") or ""))),
             ("Stand", node_mark(n)), ("Position", esc(n.get("pos") or "–"))]
    pairs += [(labels.get(k, k), esc(str(v))) for k, v in data.items() if k != "rolle"]
    if n.get("planned_for"):
        pairs.append(("Geplant", esc(n["planned_for"])))
    if n.get("handed_over_at"):
        pairs.append(("Übergeben am", esc(n["handed_over_at"])))
    if n.get("bundle"):
        b = st.bundle(doc, aid, n["bundle"]) or {}
        pairs.append(("Bündel", esc(f"{n['bundle']} · {st.BUNDLE_TEXT.get(b.get('state'), b.get('state'))}"
                                    + (f" · Vorgang {b['case']}" if b.get("case") else ""))))
    if n.get("locked"):
        pairs.append(("Gesperrt", esc(f"von {n['locked']['by']}, {n['locked']['at']}")))
    if n.get("cancel_request"):
        cr = n["cancel_request"]
        pairs.append(("Storno erbeten", esc(f"von {cr['by']}, {cr['at']}" + (f": {cr['reason']}" if cr.get("reason") else ""))))
    if n.get("cancel_refused"):
        cr = n["cancel_refused"]
        pairs.append(("Storno abgelehnt", esc(f"von {cr['decided_by']}, {cr['decided_at']}")))
    acts = node_actions(doc, who, aid, focus, n)
    kids = st.children(doc, focus)
    kid_rows = "".join(
        f'<li><a href="?id={esc(aid)}&amp;focus={esc(k)}">{esc(doc["nodes"][k]["title"])}</a> '
        f'{node_mark(doc["nodes"][k])} · <a href="?id={esc(aid)}&amp;focus={esc(focus)}&amp;ctx={esc(k)}">'
        'als Kontext</a></li>' for k in kids)

    def cart_tree(parent, depth=0):
        rows = []
        for p in cart["positions"]:
            if p["parent"] == parent and depth < 12:
                mark = " ◀" if ctx == "pos:" + p["pos"] else ""
                bad = [t for q, t in problems if q == p["pos"]]
                rows.append(
                    f'<li class="be-new">{esc(p["pos"])} · {esc(p["title"])} '
                    f'{af.badge("neu in dieser Sitzung", "test")}{esc(mark)} '
                    f'<a href="?id={esc(aid)}&amp;focus={esc(focus)}&amp;ctx=pos:{esc(p["pos"])}">als Kontext</a>'
                    f'<form method="post" action="entfernen" style="display:inline">'
                    f'<input type="hidden" name="id" value="{esc(aid)}"><input type="hidden" name="focus" value="{esc(focus)}">'
                    f'<input type="hidden" name="pos" value="{esc(p["pos"])}"> <button type="submit">entfernen</button></form>'
                    + "".join(af.msg(t, error=True) for t in bad)
                    + cart_tree("pos:" + p["pos"], depth + 1) + "</li>")
        return "<ul>" + "".join(rows) + "</ul>" if rows else ""
    in_cart = cart_tree(focus)
    cart_all = cart["positions"]
    middle_inner = (f'<h3>{esc(n.get("title") or "")}</h3>{af.facts(pairs)}{acts}'
                    + (f"<h4>Darunter</h4><ul>{kid_rows}</ul>" if kid_rows else "")
                    + (f"<h4>Neu im Warenkorb</h4>{in_cart}" if in_cart else ""))
    if cart_all:
        middle_inner += (f'<p class="oaap-muted">Warenkorb {esc(cart["number"])}: {len(cart_all)} Position(en). '
                         'Andere sehen ihn nicht, bis Sie übernehmen.</p>'
                         '<form method="post" action="uebernehmen">'
                         f'<input type="hidden" name="id" value="{esc(aid)}"><input type="hidden" name="focus" value="{esc(focus)}">'
                         '<button type="submit" class="primary">Übernehmen</button></form>')
    middle = af.card("Im Blick", middle_inner)

    # rechts: Artikel unter dem Kontext
    ctx_title = (next((p["title"] for p in cart_all if "pos:" + p["pos"] == ctx), "")
                 if ctx.startswith("pos:") else (doc["nodes"].get(ctx) or {}).get("title", ""))
    can, cannot = [], []
    for k, spec in sorted(sp.items(), key=lambda x: x[1]["title"].lower()):
        reason = st.why_not(doc, who, cart, ctx, spec)
        if reason == "nicht unter diesem Knoten bestellbar":
            continue
        if reason:
            cannot.append(f'<div class="be-art be-no">{esc(spec["title"])} '
                          f'<span class="oaap-minor">– {esc(reason)}</span></div>')
        else:
            can.append(f'<details class="be-art"><summary>{esc(spec["title"])}</summary>'
                       f'<p class="oaap-minor">{esc(spec.get("text") or "")}</p>'
                       f'{position_form(aid, ctx, spec, focus)}</details>')
    right = af.card(f"Bestellen unter „{ctx_title}“",
                    af.msg(sp_err, error=True) + ("".join(can) or af.empty("Unter diesem Knoten kann nichts bestellt werden."))
                    + "".join(cannot))
    head = af.pagehead(acc["title"], '<a class="oaap-btn" href="./">Alle Konten</a>' if who.provider else "")
    body = (head + af.msg(notice) + af.msg(error, error=True)
            + f'<div class="be-cols">{left}{middle}{right}</div>'
            + orders_card(doc, who, aid) + bundles_card(doc, who, aid)
            + shares_card(doc, who, aid) + log_card(doc, who, aid))
    return render(acc["title"], body, obj=f"Konto:{aid}")


def hidden(**kw):
    return "".join(f'<input type="hidden" name="{k}" value="{esc(str(v))}">' for k, v in kw.items())


def node_actions(doc, who, aid, oid, n):
    """Direkte Handlungen am Knoten (§5.4): sperren/entsperren, stornieren oder
    um Storno bitten; der Dienstleister entscheidet eine Bitte."""
    rights = st.rights_at(doc, who, oid)
    out = []
    h = hidden(id=aid, focus=oid, node=oid)
    if "lock" in rights and n.get("status") not in st.GONE:
        if n.get("locked"):
            out.append(f'<form method="post" action="entsperren" style="display:inline">{h}'
                       '<button type="submit">Entsperren</button></form>')
        elif n.get("article") != st.ACCOUNT or who.provider or st.is_account_admin(doc, who, aid):
            out.append(f'<form method="post" action="sperren" style="display:inline">{h}'
                       '<button type="submit">Sperren</button></form>')
    if "order" in rights and n.get("article") != st.ACCOUNT:
        if n.get("status") in st.FREE_CANCEL:
            out.append(f'<form method="post" action="storno" style="display:inline">{h}'
                       '<button type="submit">Stornieren</button></form>')
        elif n.get("status") in st.ASK_CANCEL and not n.get("cancel_request") and not who.provider:
            out.append(f'<form method="post" action="storno" style="display:inline">{h}'
                       '<input type="text" name="reason" placeholder="Grund (optional)" maxlength="300"> '
                       '<button type="submit">Um Storno bitten</button></form>')
    if who.provider and n.get("cancel_request"):
        out.append(f'<form method="post" action="storno-entscheiden" style="display:inline">{h}'
                   '<button type="submit" name="yes" value="1">Storno annehmen</button> '
                   '<button type="submit" name="yes" value="0">Storno ablehnen</button></form>')
    if n.get("locked") or "lock" in rights:
        out.append('<p class="oaap-minor">Eine Sperre hält neue Bestellungen unter diesem Knoten '
                   'auf; was läuft, läuft weiter.</p>')
    return '<div class="be-acts">' + " ".join(out) + "</div>" if out else ""


def quote_html(doc, who, aid, o):
    """Das Angebot eines Auftrags: für den Dienstleister das Formular, solange
    es offen ist; für den Kunden die Zeilen und Annehmen/Ablehnen (D19)."""
    q = o.get("quote")
    if not q:
        return ""
    state = q.get("state")
    nodes = st.quote_nodes(doc, o)
    titles = {p["pos"]: p["title"] for p in o["positions"]}
    head = f'<p><strong>Angebot:</strong> {esc(st.QUOTE_TEXT.get(state, state))}'
    if q.get("valid_until") and state == "offered":
        head += f" · gültig bis {esc(q['valid_until'])}"
    if q.get("total") and state in ("offered", "accepted", "declined", "expired"):
        head += f" · Summe {esc(q['total'].replace('.', ','))} EUR"
    head += "</p>"
    if state == "open" and who.provider:
        rows = []
        for pos, oid in nodes.items():
            nd = doc["nodes"].get(oid) or {}
            if nd.get("status") != "configured":
                continue
            rows.append(f"<tr><td>{esc(pos)}</td><td>{esc(titles.get(pos, ''))}</td>"
                        f'<td><input type="text" name="price_{esc(pos)}" inputmode="decimal" size="8" placeholder="EUR"></td>'
                        f'<td><input type="date" name="date_{esc(pos)}"></td>'
                        f'<td><input type="text" name="reject_{esc(pos)}" placeholder="Grund, wenn abgelehnt" maxlength="300"></td></tr>')
        return head + (f'<form method="post" action="angebot">{hidden(id=aid, order=o["number"])}'
                       + af.table("<tr><th>Pos.</th><th>Position</th><th>Preis</th><th>geplant</th>"
                                  "<th>abgelehnt</th></tr>", "".join(rows))
                       + f'<label>Gültig (Tage)<input type="number" name="days" min="1" max="90" value="{st.QUOTE_DAYS}"></label>'
                       '<div><button type="submit" class="primary">Angebot abgeben</button></div></form>')
    if state in ("offered", "accepted", "declined", "expired", "rejected"):
        rows = []
        for pos, ln in (q.get("lines") or {}).items():
            if "reject" in ln:
                cell = f"abgelehnt: {esc(ln['reject'])}"
            else:
                cell = f"{esc(ln['price'].replace('.', ','))} EUR" + (f" · geplant {esc(ln['date'])}" if ln.get("date") else "")
            nd = doc["nodes"].get(nodes.get(pos)) or {}
            rows.append(f"<tr><td>{esc(pos)}</td><td>{esc(titles.get(pos, ''))}</td><td>{cell}</td>"
                        f"<td>{status_badge(nd.get('status'))}</td></tr>")
        out = head + af.table("<tr><th>Pos.</th><th>Position</th><th>Angebot</th><th>Stand</th></tr>", "".join(rows))
        if state == "offered" and st.can_decide(doc, who, aid, o):
            out += (f'<form method="post" action="angebot-entscheiden">{hidden(id=aid, order=o["number"])}'
                    '<button type="submit" name="accept" value="1" class="primary">Angebot annehmen</button> '
                    '<button type="submit" name="accept" value="0">Ablehnen</button></form>')
        return out
    return head


def bundles_card(doc, who, aid):
    if not (who.provider or st.is_account_admin(doc, who, aid)):
        return ""
    rows = []
    for b in reversed(doc.get("bundles", {}).get(aid) or []):
        act = ""
        if who.provider and b.get("state") == "unsent":
            act = (f'<form method="post" action="buendel-senden" style="display:inline">'
                   f'{hidden(id=aid, bundle=b["number"])}<button type="submit">erneut senden</button></form>')
        last = (b.get("history") or [{}])[-1].get("case_status", "")
        rows.append(f"<tr><td>{esc(b['number'])}</td><td>{esc(b['order'])}</td><td>{esc(b.get('queue') or '')}</td>"
                    f"<td>{esc(b.get('case') or '–')}</td>"
                    f"<td>{esc(st.BUNDLE_TEXT.get(b.get('state'), b.get('state')))}"
                    f"{' (' + esc(last) + ')' if last else ''}"
                    f"{'<br><span class=oaap-minor>' + esc(b['error']) + '</span>' if b.get('error') else ''}"
                    f"{'<br>' + af.badge(b['warning'], 'warn') if b.get('warning') and who.provider else ''}</td>"
                    f"<td>{len(b['nodes'])}</td><td>{act}</td></tr>")
    if not rows:
        return ""
    return af.card("Bündel (Erfüllung)", af.table(
        "<tr><th>Bündel</th><th>Auftrag</th><th>Team</th><th>Vorgang</th><th>Stand</th><th>Pos.</th><th></th></tr>",
        "".join(rows[:30])))


def log_card(doc, who, aid):
    if not who.provider:
        return ""
    rows = "".join(f"<tr><td class='oaap-minor'>{esc(x['at'])}</td><td>{esc(x['by'])}</td><td>{esc(x['what'])}</td></tr>"
                   for x in reversed((doc.get("log") or {}).get(aid, [])[-15:]))
    if not rows:
        return ""
    return af.card("Protokoll (die letzten 15)", af.table("<tr><th>Wann</th><th>Wer</th><th>Was</th></tr>", rows))


def shares_card(doc, who, aid):
    """Freigabe für die eigene Plattform des Kunden (RFC-0145 §14.2): die
    Kontoverwaltung legt sie an und sieht das Ticket einmal (D16); der
    Dienstleister sieht, dass es sie gibt, und kann sie beenden."""
    admin = st.is_account_admin(doc, who, aid)
    if not (admin or who.provider):
        return ""
    try:
        mine = [s for s in (tw.call("GET", "/shares") or {}).get("shares") or []
                if s.get("ref") == aid]
    except tw.TwinError as exc:
        return af.card("Freigabe für Ihre Plattform", af.msg(exc.sentence(), True))
    rows = []
    for s in mine:
        if s.get("ended"):
            state = f"beendet {esc(s['ended'][:16].replace('T', ' '))}"
            act = ""
        else:
            seen = ((s.get("state") or {}).get("checked_at") or "")[:16].replace("T", " ")
            state = "läuft" + (f", zuletzt gelesen {esc(seen)}" if seen else ", noch nicht eingelöst")
            act = (f'<form method="post" action="freigabe-beenden" style="display:inline">'
                   f'<input type="hidden" name="id" value="{esc(aid)}">'
                   f'<input type="hidden" name="share" value="{esc(s["id"])}">'
                   '<button type="submit">beenden</button></form>')
        rows.append(f"<tr><td class='oaap-minor'>{esc(s['created'][:16].replace('T', ' '))}</td>"
                    f"<td>{state}</td><td>{act}</td></tr>")
    table = af.table("<tr><th>Angelegt</th><th>Stand</th><th></th></tr>", "".join(rows),
                     "Noch keine Freigabe.")
    text = ('<p class="oaap-muted">Mit einer Freigabe bekommt Ihre eigene OAAP-Plattform eine '
            'Kopie dieses Bestands, die sich selbst aktuell hält: Ihre Plattform holt die '
            'Änderungen ab. Bestellt wird weiter hier. Die Kopie enthält die Knoten, ihre Formulare '
            'und die E-Mail der Ansprechpartner (für Rückfragen zur Bestellung).</p>')
    live = any(not s.get("ended") for s in mine)
    form = ""
    if admin and not live:
        form = ('<form method="post" action="freigabe">'
                f'<input type="hidden" name="id" value="{esc(aid)}">'
                '<button type="submit" class="primary">Freigabe für meine Plattform anlegen</button>'
                '</form>')
    elif who.provider and not live:
        form = '<p class="oaap-muted">Eine Freigabe legt die Kontoverwaltung des Kunden an.</p>'
    return af.card("Freigabe für Ihre Plattform", text + table + form)


def page_ticket(aid, title, ticket, until):
    body = (af.pagehead(f"Ticket für {title}",
                        f'<a class="oaap-btn" href="konto?id={esc(aid)}">Zurück zum Konto</a>')
            + af.card("Nur jetzt sichtbar", (
                "<p><strong>Geben Sie dieses Ticket Ihrem Plattform-Administrator.</strong> Er fügt "
                "es auf Ihrer OAAP-Plattform unter <em>Integration → Eingehende Freigaben</em> ein. "
                f"Einlösbar bis {esc((until or '')[:16].replace('T', ' '))} UTC, genau einmal. "
                "Danach zeigt diese Seite es nie wieder; geht es verloren, beenden Sie die "
                "Freigabe und legen eine neue an.</p>"
                f'<textarea readonly rows="6" style="width:100%;font-family:monospace">{esc(ticket)}</textarea>'),
                "oaap-warn"))
    return render(f"Ticket für {title}", body)


def orders_card(doc, who, aid):
    """Aufträge: der Dienstleister und die Kontoverwaltung sehen alle, andere
    ihre eigenen (§9.2). Ein Angebot steht unter seinem Auftrag."""
    rows = []
    admin = st.is_account_admin(doc, who, aid)
    for o in reversed(doc.get("orders", {}).get(aid) or []):
        if not (who.provider or admin) and o.get("by") != who.user:
            continue
        rows.append(f'<tr><td>{esc(o["number"])}</td><td class="oaap-minor">{esc(o["at"])}<br>{esc(o.get("by") or "")}</td>'
                    f'<td>{esc(", ".join(p["title"] for p in o["positions"]))}{quote_html(doc, who, aid, o)}</td></tr>')
    if not rows:
        return ""
    return af.card("Aufträge", af.table("<tr><th>Auftrag</th><th>Übernommen</th><th>Positionen</th></tr>",
                                        "".join(rows[:20])))


# ------------------------------------------------------------------ Aktionen
def create_account(doc, who, title, name, email):
    """Ein Konto: Wurzelknoten und erster Ansprechpartner mit Kontoverwaltung,
    in einem Sammelschreiben; danach die Einladung."""
    aid = secrets.token_hex(4)          # nicht erratbar, keine Reihenfolge (§10 Nr. 2)
    root_key, contact_key = f"{aid}/root", f"{aid}/W-000000/0010"
    ops = [{"op": "upsert", "key": root_key, "type": "StockNode", "title": title,
            "groups": {"bestand.node": {"attributes": {"stockArticle": st.ACCOUNT,
                                                       "stockKey": "Konto"}}}},
           {"op": "upsert", "key": contact_key, "type": "StockNode", "title": name,
            "groups": {"bestand.node": {"attributes": {
                "stockArticle": "ansprechpartner", "stockKey": "W-000000/0010",
                "stockData": json.dumps({"name": name, "rolle": "account_admin"}, ensure_ascii=False)},
                "relations": [{"key": "stockPartOf", "target_key": root_key}]},
                "bestand.contact": {"attributes": {"stockEmail": email}, "relations": [
                    {"key": "stockResponsibleFor", "target_key": root_key,
                     "annotations": {"stockRole": "account_admin"}}]}}},
           {"op": "status", "key": root_key, "to": "ordered", "reason": "Konto angelegt"},
           {"op": "status", "key": root_key, "to": "handed_over", "reason": "Konto angelegt"},
           {"op": "status", "key": contact_key, "to": "ordered", "reason": "Konto angelegt"},
           {"op": "status", "key": contact_key, "to": "in_work",
            "reason": "wartet auf die Bestätigung der E-Mail"}]
    res = tw.batch(f"{aid}-anlage", ops)
    ids = [r["id"].rsplit(":", 1)[-1] for r in res["results"] if r.get("op") == "upsert"]
    root, contact = ids
    doc.setdefault("accounts", {})[aid] = {"title": title, "root": root, "counter": 0,
                                          "created_by": who.user, "created_at": now()}
    doc.setdefault("nodes", {})[root] = {"account": aid, "parent": None, "article": st.ACCOUNT,
                                         "version": 0, "status": "handed_over", "title": title,
                                         "pos": "", "data": {}, "contact": False, "user_id": None}
    doc["nodes"][contact] = {"account": aid, "parent": root, "article": "ansprechpartner",
                             "version": 0, "status": "in_work", "title": name,
                             "pos": "W-000000/0010", "data": {"name": name, "rolle": "account_admin"},
                             "contact": True, "user_id": None}
    return aid, contact


def now():
    return time.strftime("%Y-%m-%d %H:%M")


# ------------------------------------------------------------------ MCP-Tür
door = mcpdoor.Door(f"oaap-{APP_ID}", VERSION,
                    "Den Bestand eines Kundenkontos lesen -- nur so weit, wie die fragende "
                    "Person zuständig ist.")


@door.tool("bestand_read", "Bestand lesen",
           "Liest den Bestand, für den die Person zuständig ist: Knoten mit Art, Stand und Pfad.",
           {"q": {"type": "string", "description": "Suchwort im Titel, leer für alle"}})
def _mcp_read(args, who_d):
    with LOCK:
        doc = load()
        if not who_d.get("roles"):
            raise mcpdoor.Refused("Dafür braucht es eine angemeldete Sitzung.")
        w = st.Who(who_d.get("user"), who_d.get("user_id"), who_d.get("roles"))
        if not w.provider:
            rec = doc.get("people", {}).get(w.user_id)
            if not rec:
                raise mcpdoor.Refused("Sie sind in keinem Konto als Ansprechpartner eingetragen.")
            w.account, w.node = rec["account"], rec["node"]
            try:
                w.duties = duties_of(rec["node"])
            except tw.TwinError:
                raise mcpdoor.Refused("Der Zwilling antwortet gerade nicht.") from None
    q = af.Query({"q": str(args.get("q") or "")})
    out = []
    for oid, n in doc.get("nodes", {}).items():
        if "see" not in st.rights_at(doc, w, oid) or not q.matches(n.get("title")):
            continue
        path = [doc["nodes"][p]["title"] for p in reversed(st.path_up(doc, oid))]
        out.append({"titel": n.get("title"), "art": n.get("article"),
                    "stand": st.STATUS_TEXT.get(n.get("status"), n.get("status")),
                    "pfad": " / ".join(path), "position": n.get("pos") or None})
    out.sort(key=lambda x: x["pfad"])
    return {"knoten": out[:200], "anzahl": len(out), "gekuerzt": len(out) > 200}


door.prompt("bestand_ueberblick", "Überblick über meinen Bestand",
            "Fasst den Bestand zusammen, gegliedert nach Standorten.",
            "Fasse meinen Bestand zusammen (bestand_read): je Standort, was darunter steht und "
            "was noch nicht übergeben ist.")


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "oaap-bestand/" + VERSION

    def log_message(self, fmt, *args):
        sys.stdout.write("%s %s\n" % (self.address_string(), fmt % args))

    def send_html(self, status, text):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, doc):
        body = json.dumps(doc, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, where):
        self.send_response(303)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def read_form(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(max(0, min(length, 64 * 1024))).decode("utf-8", "replace")
        form = {}
        for pair in raw.split("&"):
            k, _, v = pair.partition("=")
            if k:
                form[unquote_plus(k)] = unquote_plus(v)
        return form

    def nothing(self, text="Diese Seite gibt es nicht oder sie ist nicht für Sie."):
        # derselbe Satz für „gibt es nicht“ und „nicht Ihres“ (§10 Nr. 2)
        self.send_html(404, render("Nicht gefunden", af.empty(esc(text))))

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/mcp":
            door.serve(self)
            return
        path = parsed.path.rstrip("/") or "/"
        if path == "/healthz":
            self.send_json(200, {"status": "ok", "version": VERSION, "twin": tw.configured(),
                                 "people": bool(PEOPLE_URL and PEOPLE_KEY),
                                 "cases": bool(CASES_URL and CASES_KEY),
                                 "events": bool(EVENTS_KEY), "push": bool(EVENTS_SECRET)})
            return
        if not self.headers.get("X-OAAP-Roles"):
            self.send_html(403, render("Anmeldung nötig", af.card("", "<p>Bitte anmelden.</p>")))
            return
        if not tw.configured():
            self.send_html(200, render("Keine Verbindung", af.card(
                "Keine Verbindung zum Zwilling", "<p>Diese Instanz ist nicht mit dem Zwilling "
                "des Mandanten verbunden.</p>", "oaap-warn")))
            return
        params = parse_qs(parsed.query)
        g = lambda k: (params.get(k) or [""])[0]   # noqa: E731
        with LOCK:
            doc = load()
            try:
                who = who_from(self.headers, doc)
            except tw.TwinError as exc:
                self.send_html(503, render("Zwilling", af.msg(exc.sentence(), True)))
                return
            if path == "/":
                if who.provider:
                    self.send_html(200, page_home(doc, who))
                elif who.account:
                    self.redirect(f"konto?id={who.account}")
                else:
                    self.send_html(200, render("Bestand", af.empty(
                        "Sie sind noch in keinem Konto als Ansprechpartner eingetragen.")))
                return
            if path == "/konto":
                aid = g("id")
                if aid not in doc.get("accounts", {}):
                    self.nothing()
                    return
                if who.provider and refresh_contacts(doc, aid):
                    save(doc)
                host = (self.headers.get("X-Forwarded-Host") or "").split(",")[0].strip()
                if who.provider and host and doc.get("site") != "https://" + host:
                    doc["site"] = "https://" + host
                    save(doc)
                gone = st.expire_quotes(doc, aid, today())
                if gone:
                    try:
                        write_changes(doc, aid, gone, "Angebot abgelaufen")
                        save(doc)
                    except tw.TwinError:
                        doc = load()
                page = page_account(doc, who, aid, g("focus"), g("ctx"))
                if page is None:
                    self.nothing()
                    return
                self.send_html(200, page)
                return
        self.nothing()

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/mcp":
            door.serve(self)
            return
        if path == "/oaap/events":
            self.events_push()
            return
        path = path.rstrip("/") or "/"
        if not self.headers.get("X-OAAP-Roles") or not tw.configured():
            self.nothing()
            return
        form = self.read_form()
        aid, focus = form.get("id", ""), form.get("focus", "")
        with LOCK:
            doc = load()
            try:
                who = who_from(self.headers, doc)
            except tw.TwinError as exc:
                self.send_html(503, render("Zwilling", af.msg(exc.sentence(), True)))
                return
            if path == "/konto-neu":
                if not who.provider:
                    self.nothing()
                    return
                title = (form.get("title") or "").strip()
                name = (form.get("name") or "").strip()
                email = (form.get("email") or "").strip()
                if not (title and name and st.EMAIL_RE.match(email)):
                    self.send_html(200, page_home(doc, who, "Name, Ansprechpartner und eine gültige "
                                                           "E-Mail sind nötig."))
                    return
                try:
                    aid, contact = create_account(doc, who, title, name, email)
                except tw.TwinError as exc:
                    self.send_html(200, page_home(doc, who, f"Der Zwilling hat abgelehnt: {exc.sentence()}"))
                    return
                save(doc)
                try:
                    invite(doc, contact, name, email)
                    note = f"Konto angelegt. {name} ist eingeladen."
                except PeopleError as exc:
                    note = f"Konto angelegt, aber die Einladung ging nicht: {exc}"
                save(doc)
                self.send_html(200, page_account(doc, who, aid, "", "", notice=note))
                return
            if aid not in doc.get("accounts", {}) or not st.visible_roots(doc, who, aid):
                self.nothing()
                return
            cart = st.cart_of(doc, who, aid)
            if path == "/position":
                ctx = form.get("ctx", "")
                try:
                    spec = specs().get(form.get("article", ""))
                    if spec is None:
                        raise st.Refused("Diesen Artikel gibt es nicht mehr.")
                    data = st.form_data(spec, form)
                    p = st.add_position(doc, who, aid, ctx, spec, data)
                except (st.Refused, tw.TwinError) as exc:
                    why = exc.sentence() if isinstance(exc, tw.TwinError) else str(exc)
                    self.send_html(200, page_account(doc, who, aid, focus, ctx, error=why))
                    return
                save(doc)
                self.send_html(200, page_account(doc, who, aid, focus, "pos:" + p["pos"],
                                                 notice=f"Position {p['pos']} liegt im Warenkorb."))
                return
            if path == "/entfernen":
                gone = st.remove_position(cart, form.get("pos", ""))
                save(doc)
                self.send_html(200, page_account(doc, who, aid, focus, "",
                                                 notice=f"{len(gone)} Position(en) entfernt."))
                return
            if path == "/uebernehmen":
                self.submit(doc, who, aid, focus, cart)
                return
            if path in ("/sperren", "/entsperren", "/storno", "/storno-entscheiden", "/angebot",
                        "/angebot-entscheiden", "/buendel-senden"):
                self.stage2(path, doc, who, aid, focus, form)
                return
            if path == "/freigabe":
                if not st.is_account_admin(doc, who, aid):
                    self.nothing()
                    return
                acc = doc["accounts"][aid]
                host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or ""
                try:
                    res = tw.call("POST", "/shares", {
                        "root": tw.urn(acc["root"]), "ref": aid, "title": acc["title"],
                        "site": "https://" + host.split(",")[0].strip() if host else ""})
                except tw.TwinError as exc:
                    self.send_html(200, page_account(doc, who, aid, focus, "",
                                                     error=f"Keine Freigabe: {exc.sentence()}"))
                    return
                self.send_html(200, page_ticket(aid, acc["title"], res.get("ticket") or "",
                                                res.get("until")))
                return
            if path == "/freigabe-beenden":
                sid = form.get("share", "")
                if not (who.provider or st.is_account_admin(doc, who, aid)):
                    self.nothing()
                    return
                try:
                    mine = [s for s in (tw.call("GET", "/shares") or {}).get("shares") or []
                            if s.get("ref") == aid and s.get("id") == sid]
                    if not mine:
                        raise st.Refused("Diese Freigabe gibt es in diesem Konto nicht.")
                    tw.call("POST", f"/shares/{urllib.parse.quote(sid, safe='')}/end", {})
                except (st.Refused, tw.TwinError) as exc:
                    why = exc.sentence() if isinstance(exc, tw.TwinError) else str(exc)
                    self.send_html(200, page_account(doc, who, aid, focus, "", error=why))
                    return
                self.send_html(200, page_account(doc, who, aid, focus, "",
                                                 notice="Freigabe beendet. Ihre Plattform behält "
                                                        "die Kopie, sie bekommt nichts mehr."))
                return
        self.nothing()

    def events_push(self):
        """Der Push der Plattform (RFC-0127 §7): signiert, ohne Person."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        body = self.rfile.read(max(0, min(length, 256 * 1024)))
        if not verify_push(self.headers.get("X-OAAP-Signature"), body):
            self.send_json(401, {"error": "Signatur fehlt oder passt nicht."})
            return
        try:
            ev = json.loads(body or b"{}")
        except ValueError:
            self.send_json(400, {"error": "CloudEvent als JSON erwartet."})
            return
        if take_event(ev if isinstance(ev, dict) else {}):
            self.send_json(200, {"ok": True})
        else:
            self.send_json(503, {"error": "Der Zwilling schreibt gerade nicht; bitte später."})

    def stage2(self, path, doc, who, aid, focus, form):
        """Sperren, Storno, Angebot, Bündel (RFC-0123 Stufe 2). Jede Handlung
        ändert erst den Speicher im Arbeitsspeicher, schreibt dann den Zwilling
        und speichert nur nach Erfolg."""
        oid = form.get("node", "")
        notes = []
        try:
            if path in ("/sperren", "/entsperren"):
                st.set_lock(doc, who, aid, oid, path == "/sperren", now())
                notes.append("Gesperrt: darunter wird nichts mehr bestellt." if path == "/sperren"
                             else "Entsperrt.")
            elif path == "/storno":
                changes, note = st.cancel(doc, who, aid, oid, form.get("reason", ""), now())
                write_changes(doc, aid, changes, "Storno")
                notes.append(note)
            elif path == "/storno-entscheiden":
                changes = st.decide_cancel(doc, who, aid, oid, form.get("yes") == "1", now())
                write_changes(doc, aid, changes, "Storno angenommen")
                notes.append("Storniert." if changes else "Bitte um Storno abgelehnt.")
            elif path == "/angebot":
                number = form.get("order", "")
                lines = {}
                for k, v in form.items():
                    for pre in ("price_", "date_", "reject_"):
                        if k.startswith(pre):
                            lines.setdefault(k[len(pre):], {})[pre[:-1]] = v
                changes = st.issue_quote(doc, who, aid, number, lines, form.get("days"), today())
                write_changes(doc, aid, changes, f"Angebot {number}")
                notes.append(f"Angebot zu {number} abgegeben.")
            elif path == "/angebot-entscheiden":
                number = form.get("order", "")
                accept = form.get("accept") == "1"
                changes = st.decide_quote(doc, who, aid, number, accept, today())
                write_changes(doc, aid, changes, f"Angebot {number}")
                notes.append(f"Angebot zu {number} {'angenommen' if accept else 'abgelehnt'}.")
                notes += send_due(doc, aid)
            elif path == "/buendel-senden":
                b = st.bundle(doc, aid, form.get("bundle", ""))
                if not who.provider or b is None or b.get("state") != "unsent":
                    raise st.Refused("Dieses Bündel wartet nicht auf das Senden.")
                notes.append(send_bundle(doc, aid, b, specs()))
        except (st.Refused, tw.TwinError) as exc:
            why = exc.sentence() if isinstance(exc, tw.TwinError) else str(exc)
            self.send_html(200, page_account(load(), who, aid, focus, "", error=why))
            return
        save(doc)
        self.send_html(200, page_account(doc, who, aid, focus or oid, "", notice=" ".join(notes)))

    def submit(self, doc, who, aid, focus, cart):
        if not cart["positions"]:
            self.send_html(200, page_account(doc, who, aid, focus, "", error="Der Warenkorb ist leer."))
            return
        try:
            sp = specs(fresh=True)
        except tw.TwinError as exc:
            self.send_html(200, page_account(doc, who, aid, focus, "", error=exc.sentence()))
            return
        problems = st.check_cart(doc, who, aid, cart, sp)
        if problems:
            self.send_html(200, page_account(
                doc, who, aid, focus, "", problems=problems,
                error="Nichts übernommen: bitte die markierten Positionen ansehen."))
            return
        ops = st.batch_ops(doc, aid, cart, sp, tw.urn)
        try:
            res = tw.batch(f"{aid}-{cart['number']}", ops)
        except tw.TwinError as exc:
            self.send_html(200, page_account(doc, who, aid, focus, "",
                                             error=f"Nichts übernommen: {exc.sentence()}"))
            return
        positions = list(cart["positions"])
        order, by_pos = st.apply_result(doc, who, aid, cart, sp, res["results"], now())
        save(doc)
        notes = [f"Auftrag {order['number']} übernommen: {len(positions)} Position(en)."]
        if order.get("quote"):
            notes.append(f"{len(order['quote']['positions'])} Position(en) warten auf ein Angebot "
                         "des Dienstleisters.")
        notes += send_due(doc, aid)
        for p in positions:
            if sp[p["article"]].get("contact") and doc["nodes"][by_pos[p["pos"]]]["status"] == "in_work":
                try:
                    invite(doc, by_pos[p["pos"]], p["data"].get("name"), p["data"].get("email"))
                    notes.append(f"{p['data'].get('name')} ist eingeladen.")
                except PeopleError as exc:
                    notes.append(f"Einladung an {p['data'].get('name')} ging nicht: {exc}")
        save(doc)
        self.send_html(200, page_account(doc, who, aid, focus, "", notice=" ".join(notes)))


def main():
    sys.stdout.write(f"{APP_NAME} {VERSION} auf Port {PORT} -- Zwilling: "
                     f"{'konfiguriert' if tw.configured() else 'FEHLT'}, Einladungen: "
                     f"{'ja' if PEOPLE_URL and PEOPLE_KEY else 'nein'}\n")
    sys.stdout.write(f"  Vorgänge: {'ja' if CASES_URL and CASES_KEY else 'nein'}, Ereignisse: "
                     f"{'Push+Feed' if EVENTS_SECRET and EVENTS_KEY else ('Feed' if EVENTS_KEY else 'nein')}\n")
    sys.stdout.flush()
    if EVENTS_KEY:
        threading.Thread(target=feed_loop, daemon=True).start()
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
