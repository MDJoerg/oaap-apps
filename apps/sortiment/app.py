"""Sortiment -- die Artikel eines Dienstleisters (RFC-0123 §3, Stufe 1).

Der Dienstleister pflegt hier Artikel mit Versionen, ihre Formularfelder und
die Regel, unter welchem Knoten des Bestands sie bestellt werden dürfen. Die
Artikel liegen im eigenen Speicher dieser App (D3, /data/sortiment.json);
jede freigegebene Version wird in den Zwilling gespiegelt (Typ StockArticle,
Gruppe sortiment.article), damit die App `bestand` sie lesen kann, ohne diese
App zu kennen.

Stufe 1 kennt nur Datenartikel (Klasse C, sofort erzeugt). Beim ersten Start
legt die App die sechs Datenartikel der Stufe 1 an (Standort, Gebäude, Etage,
Raum, Arbeitsplatz, Ansprechpartner).
"""
import html
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote_plus, urlparse

import appframe as af
import articles as ar
import mcpdoor
import twinv1 as tw

APP_NAME = "Sortiment"
APP_ID = "sortiment"
VERSION = "0.2.1"
PORT = 8000
DATA_DIR = os.environ.get("SORTIMENT_DATA_DIR", "/data")
STORE = os.path.join(DATA_DIR, "sortiment.json")
ARTICLE_TYPE = "StockArticle"
GROUP = "sortiment.article"
EDITORS = {"admin", "keyuser", "tenant_admin"}

esc = html.escape
LOCK = threading.RLock()
CLASS_TEXT = {"A": "Ware", "B": "Leistung", "C": "Datenobjekt"}
STATE_TEXT = {"draft": ("Entwurf", "info"), "released": ("freigegeben", "ok"),
              "withdrawn": ("zurückgezogen", "warn")}


# ------------------------------------------------------------------ Speicher
def load():
    try:
        with open(STORE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"articles": {}, "mirror": {}}


def save(doc):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, STORE)


def ensure_seed():
    """Legt die mitgelieferten Artikel an -- auch die, die eine spätere Version
    mitbringt, aber nie einen, den es schon gab (auch nicht nach Löschen)."""
    with LOCK:
        doc = load()
        arts = doc.setdefault("articles", {})
        seeded = set(doc.get("seeded") or arts.keys())
        changed = False
        for a in ar.seed():
            if a["key"] not in seeded and a["key"] not in arts:
                arts[a["key"]] = a
                changed = True
            seeded.add(a["key"])
        if changed or doc.get("seeded") is None:
            doc["seeded"] = sorted(seeded)
            doc.setdefault("mirror", {})
            save(doc)


# ------------------------------------------------------------------ Spiegel
def mirror_ops(article):
    """Die Upsert-Operation für den Zwilling: die bestellbare Version, oder --
    zurückgezogen / ohne Freigabe -- der Vermerk ohne bestellbare Version."""
    v = ar.current(article)
    last = max((x for x in article.get("versions") or [] if x.get("state") == "released"),
               key=lambda x: x["version"], default=None)
    shown = v or last
    if shown is None:
        return None
    state = "released" if v else "withdrawn"
    return {"op": "upsert", "key": "article:" + article["key"], "type": ARTICLE_TYPE,
            "title": shown["title"],
            "groups": {GROUP: {"attributes": {
                "articleKey": article["key"], "articleVersion": shown["version"],
                "articleState": state,
                "articleSpec": json.dumps(ar.spec(article, shown), ensure_ascii=False)}}}}


def mirror(keys=None):
    """Spiegelt die genannten (oder alle) Artikel; gibt (gespiegelt, Fehlersatz)."""
    with LOCK:
        doc = load()
    ops = []
    for key, a in sorted(doc.get("articles", {}).items()):
        if keys is not None and key not in keys:
            continue
        op = mirror_ops(a)
        if op:
            ops.append(op)
    if not ops:
        return 0, ""
    if not tw.configured():
        return 0, "Diese Instanz ist nicht mit dem Zwilling verbunden."
    stamp = time.strftime("%Y%m%dT%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    try:
        for i in range(0, len(ops), 200):
            tw.batch(f"sortiment-{stamp}-{i}", ops[i:i + 200])
    except tw.TwinError as exc:
        return 0, f"Der Zwilling hat abgelehnt: {exc.sentence()}"
    with LOCK:
        doc = load()
        for op in ops:
            doc.setdefault("mirror", {})[op["key"][8:]] = {
                "at": time.strftime("%Y-%m-%d %H:%M"),
                "version": op["groups"][GROUP]["attributes"]["articleVersion"],
                "state": op["groups"][GROUP]["attributes"]["articleState"]}
        save(doc)
    return len(ops), ""


# ------------------------------------------------------------------ Seiten
def render(title, body, obj=None):
    return af.page(title, body, app=APP_NAME, version=VERSION, product=APP_ID, obj=obj,
                   obj_title=title if obj else None,
                   style=".so-spec code{white-space:pre-wrap}.so-grid td{vertical-align:top}")


def state_badge(state):
    t, k = STATE_TEXT.get(state, (state, ""))
    return af.badge(t, k)


def under_text(under, arts):
    return ", ".join("Konto" if u == ar.ACCOUNT else
                     (ar.current(arts[u]) or {"title": u})["title"] if u in arts else u
                     for u in under or [])


def page_list(params, notice=""):
    with LOCK:
        doc = load()
    arts = doc.get("articles", {})
    rows = list(arts.values())
    q = af.Query(params, filters=("klasse",), default_sort="titel")
    if q.filters.get("klasse"):
        rows = [a for a in rows if (ar.current(a) or a["versions"][-1])["class"] == q.filters["klasse"]]

    def cur(a):
        return ar.current(a) or a["versions"][-1]
    cols = [("Artikel", "titel", lambda a: cur(a)["title"], ""),
            ("Klasse", "klasse", lambda a: cur(a)["class"], ""),
            ("Bestellbar unter", "unter", lambda a: under_text(cur(a).get("under"), arts), ""),
            ("Version", "version", lambda a: cur(a)["version"], "oaap-minor"),
            ("Im Zwilling", "spiegel", lambda a: (doc.get("mirror", {}).get(a["key"]) or {}).get("at", ""),
             "oaap-minor")]

    def row(a):
        v = cur(a)
        stand = ("zurückgezogen" if a.get("withdrawn") else
                 ("" if ar.current(a) else "noch nicht freigegeben"))
        m = doc.get("mirror", {}).get(a["key"]) or {}
        return (f'<tr><td><a href="artikel?key={esc(a["key"])}">{esc(v["title"])}</a>'
                f'{" " + af.badge(stand, "warn") if stand else ""}</td>'
                f'<td>{esc(CLASS_TEXT.get(v["class"], v["class"]))}</td>'
                f'<td>{esc(under_text(v.get("under"), arts))}</td>'
                f'<td class="oaap-minor">{v["version"]}</td>'
                f'<td class="oaap-minor">{esc(m.get("at", "–"))}</td></tr>')
    actions = ('<a class="oaap-btn primary" href="neu">Neuer Artikel</a> '
               '<form method="post" action="spiegeln" style="display:inline">'
               '<button type="submit">Alle in den Zwilling spiegeln</button></form>')
    body = (af.pagehead("Artikel", actions) + af.msg(notice)
            + af.list_report(q, rows, cols, row, noun="Artikel", placeholder="Titel",
                             choices=[("klasse", "Klasse", [(k, CLASS_TEXT[k]) for k in ar.CLASSES])],
                             empty_text="Noch keine Artikel."))
    return render("Artikel", body)


def version_form(action, key, v, arts, notice="", new_article=False):
    under_opts = "".join(
        f'<label class="oaap-check"><input type="checkbox" name="under" value="{esc(k)}"'
        f'{" checked" if k in (v.get("under") or []) else ""}> {esc(t)}</label>'
        for k, t in [(ar.ACCOUNT, "Konto (Wurzel)")]
        + sorted(((k, (ar.current(a) or a["versions"][-1])["title"]) for k, a in arts.items()
                  if k != key), key=lambda x: x[1].lower()))
    kfield = (f'<label>Kennung<input type="text" name="key" required pattern="[a-z][a-z0-9_]{{1,39}}" '
              f'value="{esc(key or "")}"></label>' if new_article else
              f'<input type="hidden" name="key" value="{esc(key)}">')
    return (af.msg(notice, error=True)
            + f'<form class="oaap-form" method="post" action="{esc(action)}">{kfield}'
            f'<label>Titel<input type="text" name="title" required value="{esc(v.get("title", ""))}"></label>'
            f'<label>Beschreibung<textarea name="text" rows="2">{esc(v.get("text", ""))}</textarea></label>'
            '<label>Klasse<select name="class">'
            + "".join(f'<option value="{c}"{" selected" if v.get("class", "C") == c else ""}>'
                      f'{c} – {CLASS_TEXT[c]}</option>' for c in ar.CLASSES)
            + '</select></label>'
            f'<fieldset><legend>Bestellbar unter</legend>{under_opts}</fieldset>'
            '<label>Felder (eine Zeile je Feld: kennung|Bezeichnung|typ|Pflicht ja/nein|'
            'Änderung free/by_article/fixed|eindeutig im Konto ja/nein)'
            f'<textarea name="fields" rows="6" class="oaap-mono">{esc(ar.field_text(v.get("fields")))}</textarea></label>'
            f'<label>Höchstens je Kontext<input type="number" min="1" name="max_per_context" '
            f'value="{esc(str(v.get("max_per_context") or ""))}"></label>'
            f'<label class="oaap-check"><input type="checkbox" name="contact" value="1"'
            f'{" checked" if v.get("contact") else ""}> Ansprechpartner (Einladung und Zuständigkeit)</label>'
            '<label>Angebot<select name="quote_required">'
            + "".join(f'<option value="{k}"{" selected" if str(v.get("quote_required")) == k else ""}>{t}</option>'
                      for k, t in (("None", "wie die Klasse (Leistung ja, Datenobjekt nein)"),
                                   ("True", "immer erst ein Angebot"), ("False", "ohne Angebot")))
            + '</select></label>'
            f'<label>Eingang des Teams (nur Leistungen; Kennung eines Eingangs in den Vorgängen -- '
            f'fehlt er dort, zeigt Bestand es dem Dienstleister)'
            f'<input type="text" name="queue" pattern="[a-z0-9][a-z0-9_-]{{0,39}}" '
            f'value="{esc(v.get("queue") or "")}"></label>'
            '<div><button type="submit" class="primary">Als Entwurf speichern</button></div></form>')


def page_article(key, notice="", error=""):
    with LOCK:
        doc = load()
    arts = doc.get("articles", {})
    a = arts.get(key)
    if a is None:
        return None
    cur = ar.current(a)
    v_last = a["versions"][-1]
    m = doc.get("mirror", {}).get(key) or {}
    pairs = [("Kennung", f"<code>{esc(key)}</code>"),
             ("Bestellbar", af.badge("ja, Version %d" % cur["version"], "ok") if cur
              else af.badge("nein", "warn")),
             ("Im Zwilling", esc(f'Version {m["version"]}, {m["at"]}' if m else "noch nicht"))]
    rows = []
    for v in sorted(a["versions"], key=lambda x: -x["version"]):
        acts = ""
        if v["state"] == "draft":
            acts = (f'<form method="post" action="freigeben" style="display:inline">'
                    f'<input type="hidden" name="key" value="{esc(key)}">'
                    f'<input type="hidden" name="version" value="{v["version"]}">'
                    '<button type="submit" class="primary">Freigeben</button></form>')
        rows.append(f'<tr><td>{v["version"]}</td><td>{state_badge(v["state"])}</td>'
                    f'<td>{esc(v["title"])}</td><td>{esc(under_text(v.get("under"), arts))}</td>'
                    f'<td>{esc(", ".join(f["label"] + ("*" if f.get("required") else "") for f in v.get("fields") or []))}</td>'
                    f'<td>{acts}</td></tr>')
    table = af.table("<tr><th>Version</th><th>Stand</th><th>Titel</th><th>Bestellbar unter</th>"
                     "<th>Felder (* Pflicht)</th><th></th></tr>", "".join(rows))
    act = (f'<a class="oaap-btn" href="version?key={esc(key)}">Neue Version</a> '
           + ('' if a.get("withdrawn") else
              f'<form method="post" action="zurueckziehen" style="display:inline">'
              f'<input type="hidden" name="key" value="{esc(key)}">'
              '<button type="submit">Zurückziehen</button></form>')
           + (f'<form method="post" action="wieder" style="display:inline">'
              f'<input type="hidden" name="key" value="{esc(key)}">'
              '<button type="submit">Wieder bestellbar machen</button></form>'
              if a.get("withdrawn") else ""))
    body = (af.back("./") + f'<div class="oaap-objhead"><h1>{esc((cur or v_last)["title"])}</h1>'
            f'{af.facts(pairs)}</div>' + af.msg(notice) + af.msg(error, error=True)
            + f'<div>{act}</div>' + af.card("Versionen", table)
            + af.card("Beschreibung", f'<p>{esc((cur or v_last).get("text") or "–")}</p>'))
    return render((cur or v_last)["title"], body, obj=f"Artikel:{key}")


def parse_version(form, arts, key):
    try:
        mpc = int(form["max_per_context"]) if (form.get("max_per_context") or "").strip() else None
    except ValueError:
        raise ar.Bad("„Höchstens je Kontext“ ist eine Zahl.") from None
    v = {"title": (form.get("title") or "").strip(), "text": (form.get("text") or "").strip(),
         "class": form.get("class") or "C", "under": form.get("under_list") or [],
         "fields": ar.field_lines(form.get("fields") or ""), "max_per_context": mpc,
         "contact": form.get("contact") == "1",
         "quote_required": {"True": True, "False": False}.get(form.get("quote_required") or ""),
         "queue": (form.get("queue") or "").strip()}
    ar.check_version(v, set(arts) - {key})
    return v


# ------------------------------------------------------------------ MCP-Tür
door = mcpdoor.Door(f"oaap-{APP_ID}", VERSION,
                    "Die bestellbaren Artikel des Dienstleisters lesen: Felder und unter "
                    "welchem Knoten des Bestands sie bestellt werden dürfen.")


@door.tool("sortiment_list", "Artikel auflisten",
           "Listet die bestellbaren Artikel mit Klasse, Feldern und „bestellbar unter“.",
           {"q": {"type": "string", "description": "Suchwort im Titel, leer für alle"}})
def _mcp_list(args, who):
    if not who.get("roles"):
        raise mcpdoor.Refused("Dafür braucht es eine angemeldete Sitzung.")
    with LOCK:
        doc = load()
    arts = doc.get("articles", {})
    q = af.Query({"q": str(args.get("q") or "")})
    out = []
    for k, a in sorted(arts.items()):
        v = ar.current(a)
        if v and q.matches(v["title"]):
            out.append({"kennung": k, "titel": v["title"], "klasse": CLASS_TEXT[v["class"]],
                        "version": v["version"], "bestellbar_unter": under_text(v.get("under"), arts),
                        "felder": [f["label"] for f in v.get("fields") or []]})
    return {"artikel": out, "anzahl": len(out)}


door.prompt("sortiment_ueberblick", "Was kann bestellt werden?",
            "Fasst das Sortiment zusammen, gegliedert nach „bestellbar unter“.",
            "Welche Artikel gibt es (sortiment_list)? Gliedere sie danach, unter welchem Knoten "
            "sie bestellt werden, und nenne die Pflichtfelder.")


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "oaap-sortiment/" + VERSION

    def log_message(self, fmt, *args):
        sys.stdout.write("%s %s\n" % (self.address_string(), fmt % args))

    def roles(self):
        return {r.strip() for r in self.headers.get("X-OAAP-Roles", "").split(",") if r.strip()}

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
        form, under = {}, []
        for pair in raw.split("&"):
            k, _, v = pair.partition("=")
            if not k:
                continue
            k, v = unquote_plus(k), unquote_plus(v)
            if k == "under":
                under.append(v)
            else:
                form[k] = v
        form["under_list"] = under
        return form

    def editor(self):
        if self.roles() & EDITORS:
            return True
        self.send_html(403, render("Keine Berechtigung", af.card("", (
            "<p>Das Sortiment pflegen Personen mit der Rolle admin, keyuser oder "
            "tenant_admin.</p>"))))
        return False

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/mcp":
            door.serve(self)
            return
        path = parsed.path.rstrip("/") or "/"
        if path == "/healthz":
            self.send_json(200, {"status": "ok", "version": VERSION, "twin": tw.configured()})
            return
        if not self.editor():
            return
        params = parse_qs(parsed.query)
        key = (params.get("key") or [""])[0]
        with LOCK:
            arts = load().get("articles", {})
        if path == "/":
            self.send_html(200, page_list(params))
        elif path == "/artikel":
            page = page_article(key)
            self.send_html(200 if page else 404, page or render("Nicht gefunden", af.back("./")
                                                                 + af.msg("Diesen Artikel gibt es nicht.", True)))
        elif path == "/neu":
            self.send_html(200, render("Neuer Artikel", af.back("./") + af.pagehead("Neuer Artikel")
                                       + version_form("anlegen", "", {"class": "C"}, arts, new_article=True)))
        elif path == "/version" and key in arts:
            base = dict(arts[key]["versions"][-1])
            self.send_html(200, render("Neue Version", af.back(f"artikel?key={key}", "Zurück zum Artikel")
                                       + af.pagehead("Neue Version: " + base["title"])
                                       + version_form("version-speichern", key, base, arts)))
        else:
            self.send_html(404, render("Nicht gefunden", af.empty('Diese Seite gibt es nicht. <a href="./">Zur Liste</a>')))

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/mcp":
            door.serve(self)
            return
        path = path.rstrip("/") or "/"
        if not self.editor():
            return
        form = self.read_form()
        key = (form.get("key") or "").strip()
        if path == "/spiegeln":
            n, err = mirror()
            self.send_html(200, page_list({}, err or f"{n} Artikel in den Zwilling gespiegelt."))
            return
        with LOCK:
            doc = load()
            arts = doc.setdefault("articles", {})
            try:
                if path == "/anlegen":
                    if not ar.KEY_RE.match(key) or key == ar.ACCOUNT:
                        raise ar.Bad("Die Kennung ist klein, a–z, 0–9, _ (nicht „account“).")
                    if key in arts:
                        raise ar.Bad(f"Den Artikel „{key}“ gibt es schon.")
                    v = parse_version(form, arts, key)
                    arts[key] = {"key": key, "withdrawn": False,
                                 "versions": [dict(v, version=1, state="draft")]}
                    save(doc)
                    notice, mirror_it = "Als Entwurf angelegt. Erst nach „Freigeben“ ist er bestellbar.", False
                elif key not in arts:
                    raise ar.Bad("Diesen Artikel gibt es nicht.")
                elif path == "/version-speichern":
                    a = arts[key]
                    v = parse_version(form, arts, key)
                    drafts = [x for x in a["versions"] if x["state"] == "draft"]
                    if drafts:
                        drafts[-1].update(v)
                    else:
                        a["versions"].append(dict(v, version=a["versions"][-1]["version"] + 1,
                                                  state="draft"))
                    save(doc)
                    notice, mirror_it = "Entwurf gespeichert.", False
                elif path == "/freigeben":
                    a = arts[key]
                    v = next((x for x in a["versions"] if str(x["version"]) == form.get("version")
                              and x["state"] == "draft"), None)
                    if v is None:
                        raise ar.Bad("Diese Version ist kein Entwurf.")
                    ar.check_version(v, set(arts) - {key})
                    v["state"] = "released"
                    v["released_at"] = time.strftime("%Y-%m-%d %H:%M")
                    save(doc)
                    notice, mirror_it = f"Version {v['version']} freigegeben.", True
                elif path == "/zurueckziehen":
                    arts[key]["withdrawn"] = True
                    save(doc)
                    notice, mirror_it = "Zurückgezogen: nicht mehr bestellbar, alte Aufträge bleiben lesbar.", True
                elif path == "/wieder":
                    arts[key]["withdrawn"] = False
                    save(doc)
                    notice, mirror_it = "Wieder bestellbar.", True
                else:
                    self.send_html(404, render("Nicht gefunden", af.empty("Diese Aktion gibt es nicht.")))
                    return
            except ar.Bad as exc:
                if path == "/anlegen":
                    v = {"title": form.get("title", ""), "text": form.get("text", ""),
                         "class": form.get("class", "C"), "under": form.get("under_list"),
                         "contact": form.get("contact") == "1"}
                    self.send_html(200, render("Neuer Artikel", af.back("./") + af.pagehead("Neuer Artikel")
                                               + version_form("anlegen", key, v, arts, str(exc), True)))
                    return
                page = page_article(key, error=str(exc)) if key in arts else page_list({}, str(exc))
                self.send_html(200, page)
                return
        if mirror_it:
            n, err = mirror({key})
            if err:
                notice += " " + err
        self.send_html(200, page_article(key, notice=notice))


def main():
    ensure_seed()
    n, err = mirror()
    sys.stdout.write(f"{APP_NAME} {VERSION} auf Port {PORT} -- Zwilling: "
                     f"{'konfiguriert' if tw.configured() else 'FEHLT'}; gespiegelt: {n} {err}\n")
    sys.stdout.flush()
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
