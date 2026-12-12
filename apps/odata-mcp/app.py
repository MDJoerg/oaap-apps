"""OData als MCP-Werkzeuge (RFC-0150 Stufe 1, nur lesend).

Eine Instanz = ein OData-Dienst (V2 oder V4) hinter der Destination `odata`. Die
Mandanten-Administration liest auf der Seite der App `$metadata` (als sie selbst) und
hakt an, welche Entitätsmengen, Felder und Funktionen Werkzeuge werden. Ohne Freigabe
gibt es kein Werkzeug. Die MCP-Tür (/mcp) meldet nur Freigegebenes; jeder Aufruf geht
als die Person bis ins SAP (Verfahren I → Form A → Zertifikat für sap_user).

Der Kern (`odata_mcp/`) kennt OAAP nicht; `oaap_adapter.py` ist der erste Anschluss.
Nur Standardbibliothek plus appframe/ (Kopie aus lib/).
"""
import html
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import appframe as af
import oaap_adapter as oa
from odata_mcp import curation, fetch, mcp, tools

APP_NAME = "OData als MCP-Werkzeuge"
APP_ID = "odata-mcp"
VERSION = "0.1.1"
PORT = int(os.environ.get("PORT", "8000"))
DATA = os.environ.get("ODATA_DATA_DIR", "/data")
BODY_LIMIT = 4 * 1024 * 1024
esc = html.escape


def config():
    def num(k, d, lo, hi):
        try:
            return min(max(int(os.environ.get(k) or d), lo), hi)
        except ValueError:
            return d
    return {"service_path": (os.environ.get("ODATA_SERVICE_PATH") or "").strip(),
            "client": (os.environ.get("ODATA_CLIENT") or "").strip(),
            "language": (os.environ.get("ODATA_LANGUAGE") or "EN").strip().upper()[:2],
            "label": (os.environ.get("ODATA_LABEL") or "").strip(),
            "top_default": num("ODATA_TOP_DEFAULT", 20, 1, 200),
            "top_max": num("ODATA_TOP_MAX", 200, 1, 200),
            "cut": 1000, "answer_cap": 262144}


STORE = oa.FileStore(DATA)
BACKEND = oa.DestinationBackend()
_LOCK = threading.Lock()
_CACHE = {"key": None, "svc": None}


def load_model():
    raw = STORE.read("model.json")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def load_curation():
    return curation.load(STORE.read("curation.json"))


def service():
    """The current Service, rebuilt only when model or curation changed on disk."""
    m_raw, c_raw = STORE.read("model.json"), STORE.read("curation.json")
    key = (hash(m_raw), hash(c_raw), json.dumps(config(), sort_keys=True))
    with _LOCK:
        if _CACHE["key"] != key:
            m = json.loads(m_raw) if m_raw else None
            _CACHE["svc"] = tools.Service(m, curation.load(c_raw), config()) if m else None
            _CACHE["key"] = key
        return _CACHE["svc"]


def on_call(audit, who):
    STORE.append("calls.jsonl", oa.audit_line(audit, who, os.environ.get("HOSTNAME", "")))


def status():
    m, cur = load_model(), load_curation()
    svc = service()
    return {"model": m, "curation": cur, "svc": svc,
            "changed": bool(m and cur.get("revision") and cur.get("model_hash") != m["source"]["hash"]),
            "tools": len(svc.tools()) if svc else 0, "problems": svc.problems() if svc else []}


# ------------------------------------------------------------------ pages
STYLE = (".om-tree details{border:1px solid var(--oaap-border,#ddd);border-radius:6px;margin:6px 0;padding:4px 10px}"
         ".om-tree summary{cursor:pointer;padding:4px 0}"
         ".om-tree table{width:100%;border-collapse:collapse;font-size:.9em}"
         ".om-tree td,.om-tree th{padding:2px 6px;border-bottom:1px solid var(--oaap-border,#eee);text-align:left}"
         ".om-switch{display:inline-flex;gap:14px;margin:6px 0}"
         ".om-intro{width:100%;margin:2px 0}"
         ".om-desc{white-space:pre-wrap;font-size:.85em;background:var(--oaap-surface-2,#f6f6f6);padding:6px;border-radius:4px}"
         ".om-muted{opacity:.65}")


def page(title, body, active="./", status_code=200):
    tabs = [("./", "Dienst"), ("werkzeuge", "Werkzeuge")]
    return status_code, af.page(title, body, app=APP_NAME, version=VERSION, product=APP_ID,
                                tabs=tabs, active=active, style=STYLE)


def facts_block(st, cfg):
    m = st["model"]
    src = (m or {}).get("source", {})
    return af.facts([
        ("Dienst", esc(cfg["service_path"] or "— (ODATA_SERVICE_PATH fehlt)")),
        ("Version", esc(src.get("version", "—"))),
        ("Entitätsmengen", str(len((m or {}).get("entity_sets", {}))) if m else "—"),
        ("Sprache", esc(cfg["language"])),
        ("Metadaten gelesen", esc(STORE.read("model.at").decode() if STORE.read("model.at") else "nie")),
        ("Freigabe", f"Stand {st['curation'].get('revision', 0)}"
         + (f", {esc(st['curation'].get('updated_by') or '')}" if st["curation"].get("updated_by") else "")),
        ("Werkzeuge", str(st["tools"])),
    ])


def user_page(st, cfg, who=None):
    who = who or {}
    body = af.pagehead(APP_NAME) + facts_block(st, cfg)
    body += af.card("", "<p>Diese App stellt Teile eines SAP-Dienstes als Werkzeuge für Assistenten "
                    "bereit. Jeder Aufruf geht als Sie selbst ins SAP: Sie sehen dort genau, was Ihr "
                    "SAP-Benutzer sehen darf. Welche Teile freigegeben sind, entscheidet die "
                    "Mandanten-Administration.</p>")
    roles = ", ".join(who.get("roles") or []) or "keine"
    body += af.card("Freigabe pflegen", f"<p>Angemeldet als <b>{esc(who.get('name') or who.get('user') or '—')}</b> "
                    f"(Rollen: {esc(roles)}). Metadaten lesen und Teile freigeben kann nur ein Konto mit "
                    "der Rolle <code>admin</code> in diesem Mandanten; es liest die Metadaten als die "
                    "Person, also mit deren SAP-Benutzer.</p>")
    return page(APP_NAME, body)


def checkbox(name, on, label="", disabled=False):
    return (f'<label><input type="checkbox" name="{esc(name)}" value="1"'
            f'{" checked" if on else ""}{" disabled" if disabled else ""}> {esc(label)}</label>')


def set_block(m, name, sc, problems):
    es = m["entity_sets"][name]
    et = m["entity_types"].get(es["type"]) or {}
    props = et.get("properties", {})
    keys = set(et.get("key", []))
    fields = set(sc.get("fields", []))
    cols = set(sc.get("columns", []))
    req = set(es.get("required_filters", []))
    stem = tools.set_stem(name)
    on = sc.get("search") or sc.get("get")
    flags = []
    if es.get("requires_filter") or req:
        flags.append(af.badge("Filter Pflicht" + (": " + ", ".join(sorted(req)) if req else ""), "warn"))
    if es.get("searchable"):
        flags.append(af.badge("Freitextsuche", "info"))
    if es.get("draft"):
        flags.append(af.badge("Entwurf (nur aktive)", "info"))
    if on:
        flags.append(af.badge("freigegeben", "ok"))
    for who, text in problems:
        if who == name:
            flags.append(af.badge(text, "err"))
    label = es.get("label") or (et.get("header_info") or {}).get("type_name_plural") or ""
    rows = []
    for f, p in props.items():
        filt = f not in es.get("non_filterable", []) and es.get("filterable", True)
        rows.append(
            "<tr>"
            f"<td>{checkbox(f'field:{name}:{f}', f in fields or f in keys, '', disabled=f in keys)}"
            + (f'<input type="hidden" name="field:{esc(name)}:{esc(f)}" value="1">' if f in keys else "")
            + f"</td><td>{checkbox(f'col:{name}:{f}', f in cols)}</td>"
            f"<td><code>{esc(f)}</code>{' 🔑' if f in keys else ''}</td><td>{esc(p.get('label') or '')}"
            + (f'<br><span class="om-muted">{esc(p.get("quick_info"))}</span>'
               if p.get("quick_info") and p.get("quick_info") != p.get("label") else "")
            + f"</td><td>{esc(p.get('type', '').replace('Edm.', ''))}</td>"
            f"<td>{'ja' if filt else 'nein'}{' · Pflicht' if f in req else ''}</td></tr>")
    navs = et.get("navigation", {})
    nav_html = ""
    if navs:
        nav_html = ("<p><b>Mitlesen beim Einzellesen ($expand, eine Ebene):</b> "
                    + " ".join(checkbox(f"nav:{name}:{n}", n in sc.get("navigations", []),
                                        f"{n} → {v.get('target')}{' (Liste)' if v.get('many') else ''}")
                               for n, v in navs.items()) + "</p>")
    intro = sc.get("intro") or {}
    return (
        f'<details{" open" if on else ""}><summary><b>{esc(name)}</b> '
        f'<span class="om-muted">{esc(label)} · {len(props)} Felder</span> {" ".join(flags)}</summary>'
        f'<div class="om-switch">{checkbox(f"set:{name}:search", sc.get("search"), f"Suchen ({stem}_search)")}'
        f'{checkbox(f"set:{name}:get", sc.get("get"), f"Einzeln lesen ({stem}_get)")}</div>'
        f'<p>Eigener erster Satz der Beschreibung (leer = aus den Metadaten):<br>'
        f'<input class="om-intro" name="intro:{esc(name)}:search" maxlength="300" placeholder="Suchen: …" '
        f'value="{esc(intro.get("search") or "")}"><br>'
        f'<input class="om-intro" name="intro:{esc(name)}:get" maxlength="300" placeholder="Einzeln lesen: …" '
        f'value="{esc(intro.get("get") or "")}"></p>'
        '<table><thead><tr><th>frei</th><th>Spalte</th><th>Feld</th><th>Bezeichnung (aus SAP)</th>'
        f'<th>Typ</th><th>filterbar</th></tr></thead><tbody>{"".join(rows)}</tbody></table>{nav_html}</details>')


def admin_page(st, cfg, note="", error=""):
    m, cur = st["model"], st["curation"]
    body = af.pagehead("Dienst und Freigabe",
                       '<form method="post" action="lesen" style="display:inline">'
                       '<button type="submit">Metadaten lesen</button></form>')
    body += af.msg(note) + af.msg(error, error=True)
    body += facts_block(st, cfg)
    notes = STORE.read("model.notes")
    if notes:
        body += af.msg(notes.decode("utf-8", "replace"))
    if not cfg["service_path"]:
        body += af.card("Einrichtung", "<p>Es fehlt der Pfad des Dienstes. In der Instanz die "
                        "Einstellung <code>ODATA_SERVICE_PATH</code> setzen, z. B. "
                        "<code>/sap/opu/odata/sap/APL_LOG_MANAGEMENT_SRV/</code>, und die Destination "
                        "<code>odata</code> mit Weitergabe der Person binden.</p>")
        return page("Dienst", body)
    if not m:
        body += af.card("", "<p>Noch keine Metadaten. <b>Metadaten lesen</b> holt <code>$metadata</code> "
                        "als Sie selbst über die Destination. Danach ist noch <b>nichts</b> freigegeben.</p>")
        return page("Dienst", body)
    if st["changed"]:
        body += af.msg("Der Dienst hat sich geändert, seit die Freigabe gespeichert wurde. Werkzeuge, "
                       "deren Felder fehlen, sind aus, bis Sie hier neu speichern.", error=True)
    for who, text in st["problems"]:
        body += af.msg(f"{who}: {text}", error=True)
    sets = sorted(m["entity_sets"])
    main = [s for s in sets if not curation.is_helper(s)]
    helpers = [s for s in sets if curation.is_helper(s)]

    def sc_for(s):
        return cur["sets"].get(s) or curation.proposal_for_set(m, s)
    tree = "".join(set_block(m, s, sc_for(s), st["problems"]) for s in main)
    if helpers:
        tree += ("<details><summary><b>Wertehilfen</b> <span class='om-muted'>(" + str(len(helpers))
                 + ") – Hilfsmengen, normalerweise keine Werkzeuge</span></summary>"
                 + "".join(set_block(m, s, sc_for(s), st["problems"]) for s in helpers) + "</details>")
    ops_html = []
    for name, op in sorted(m["operations"].items()):
        readable = curation.is_readable_operation(op)
        oc = cur["operations"].get(name) or {}
        where = f" an {op['binding_set']}" if op.get("bound") else ""
        if readable:
            ops_html.append(f"<li>{checkbox(f'op:{name}', oc.get('enabled'), '')} "
                            f"<code>{esc(op.get('op_name') or name)}</code>{esc(where)} "
                            f"<span class='om-muted'>{esc(op.get('label') or '')} · lesend</span> "
                            f"<input class='om-intro' name='opintro:{esc(name)}' maxlength='300' "
                            f"placeholder='eigener erster Satz' value='{esc(oc.get('intro') or '')}'></li>")
        else:
            ops_html.append(f"<li class='om-muted'><code>{esc(op.get('op_name') or name)}</code>{esc(where)} "
                            f"– ändernd ({esc(op.get('http_method', ''))}), kommt mit Stufe 2</li>")
    body += ('<form method="post" action="speichern" class="om-tree">'
             + af.card("Freigabe", "<p>Nur Angehaktes wird ein Werkzeug. Die Spalten sind die Felder, "
                       "die eine Suche ohne <code>select</code> zurückgibt. Schlüsselfelder sind immer "
                       "dabei. Jeder Aufruf geht als die aufrufende Person ins SAP.</p>"
                       f"<p><label>Vorsatz der Werkzeugnamen (leer = keiner): <input name='prefix' "
                       f"maxlength='20' pattern='[a-z0-9_]*' value='{esc(cur.get('prefix') or '')}'></label></p>"
                       + tree)
             + (af.card("Funktionen", "<ul>" + "".join(ops_html) + "</ul>") if ops_html else "")
             + '<p><button type="submit">Freigabe speichern</button></p></form>')
    return page("Dienst", body)


def tools_page(st):
    svc = st["svc"]
    if not svc or not svc.tools():
        return page("Werkzeuge", af.pagehead("Werkzeuge") + af.empty("Noch kein Werkzeug freigegeben."),
                    "werkzeuge")
    parts = []
    for t in svc.tools():
        parts.append(af.card(t["name"], f"<p><b>{esc(t['title'])}</b> {af.badge('lesend', 'ok')}</p>"
                             f"<div class='om-desc'>{esc(t['description'])}</div>"
                             "<details><summary>Eingabeschema</summary><pre class='om-desc'>"
                             + esc(json.dumps(t["inputSchema"], ensure_ascii=False, indent=1)) + "</pre></details>"))
    return page("Werkzeuge", af.pagehead(f"Werkzeuge ({len(parts)})")
                + "<p>So sieht das MCP-Gateway die Werkzeuge. Eine geänderte Beschreibung sperrt das "
                "Werkzeug im Gateway, bis es dort neu freigegeben ist.</p>" + "".join(parts), "werkzeuge")


# ------------------------------------------------------------------ actions
def read_metadata(who, cfg):
    if not cfg["service_path"]:
        return "", "Es fehlt ODATA_SERVICE_PATH."
    try:
        m, xml, docs, notes = fetch.load(BACKEND, who, cfg["service_path"], cfg["client"], cfg["language"])
    except fetch.FetchError as e:
        return "", f"Metadaten nicht gelesen: {e}"
    old = load_model()
    STORE.write("metadata.xml", xml)
    STORE.write("model.json", json.dumps(m, ensure_ascii=False).encode("utf-8"))
    STORE.write("model.at", time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()).encode())
    STORE.write("model.notes", " ".join(notes).encode("utf-8"))
    same = bool(old and old["source"]["hash"] == m["source"]["hash"])
    return (f"Metadaten gelesen: {m['source']['version']}, {len(m['entity_sets'])} Entitätsmengen, "
            f"{len(m['operations'])} Operationen" + (" – unverändert." if same else ".")), ""


def save_curation(who, form):
    m = load_model()
    if not m:
        return "", "Erst die Metadaten lesen."
    prev = load_curation()
    cur = curation.from_form(m, form, prev, who.get("name") or who.get("id") or "",
                             time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    STORE.write("curation.json", curation.dump(cur))
    STORE.append("curation.log", json.dumps({"at": cur["updated_at"], "by": who.get("id"),
                                             "revision": cur["revision"],
                                             "tools": curation.enabled_count(cur)}))
    return f"Freigabe gespeichert (Stand {cur['revision']}, {curation.enabled_count(cur)} Werkzeuge).", ""


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "odata-mcp"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):   # kein Zugriffslog mit Namen oder Abfragen
        pass

    def send(self, code, body, ctype="text/html", extra=None):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def same_origin(self):
        o = self.headers.get("Origin") or ""
        return not o or urlparse(o).netloc == (self.headers.get("Host") or "")

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/healthz":
            st = status()
            return self.send(200, json.dumps({"status": "ok", "version": VERSION, "tools": st["tools"],
                                              "metadata": bool(st["model"]),
                                              "service_changed": st["changed"],
                                              "problems": len(st["problems"])}), "application/json")
        if p == "/mcp":
            return self.send(405, "", "text/plain", {"Allow": "POST"})
        who = oa.caller(self.headers)
        st, cfg = status(), config()
        if p in ("/", ""):
            code, html_ = admin_page(st, cfg) if oa.is_admin(who) else user_page(st, cfg, who)
            return self.send(code, html_)
        if p == "/werkzeuge":
            code, html_ = tools_page(st)
            return self.send(code, html_)
        return self.send(404, "Nicht gefunden.", "text/plain")

    def do_POST(self):
        p = urlparse(self.path).path
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > BODY_LIMIT:
            self.close_connection = True
            return self.send(413, "Zu groß.", "text/plain")
        body = self.rfile.read(n) if n else b""
        if p == "/mcp":
            return self.mcp(body)
        who = oa.caller(self.headers)
        if not oa.is_admin(who):
            return self.send(403, "Nur die Mandanten-Administration pflegt die Freigabe.", "text/plain")
        if not self.same_origin():
            return self.send(403, "Fremde Herkunft.", "text/plain")
        cfg = config()
        if p == "/lesen":
            note, error = read_metadata(who, cfg)
        elif p == "/speichern":
            form = parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
            note, error = save_curation(who, form)
        else:
            return self.send(404, "Nicht gefunden.", "text/plain")
        code, html_ = admin_page(status(), cfg, note, error)
        return self.send(code, html_)

    def mcp(self, body):
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self.send(415, json.dumps({"error": "MCP spricht JSON."}), "application/json")
        try:
            msg = json.loads(body or b"{}")
        except ValueError:
            return self.send(400, json.dumps({"jsonrpc": "2.0", "id": None,
                                              "error": {"code": -32700, "message": "Parse error"}}),
                             "application/json")
        cfg = config()
        out = mcp.answer(msg, oa.caller(self.headers), service, BACKEND, name="oaap-odata-mcp",
                         version=VERSION,
                         instructions=("Tools of one SAP OData service, read only. Every call runs as "
                                       "the signed-in person in SAP. Filters are structured lists, "
                                       "never OData syntax." + (f" Service: {cfg['service_path']}"
                                                                 if cfg["service_path"] else "")),
                         on_call=on_call)
        if out is None:
            return self.send(202, "", "text/plain")
        return self.send(200, json.dumps(out, ensure_ascii=False), "application/json")


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"{APP_ID} {VERSION} auf :{PORT}", file=sys.stderr)
    srv.serve_forever()


if __name__ == "__main__":
    main()
