"""Hilfe und Wiki lesen, ohne Modell (I-97 Teil 2, 0.35.0).

Der Chat ruft die lesenden Werkzeuge der Hilfe (`help_*`) und eines Wikis
(`stores_*`, oaap.work.stores/1) direkt auf, als die Person, über eine Sicht
des MCP-Gateways, die sie öffnen kann -- wie eine Ansicht, nur ohne Modell.
Hier steht, was ohne Netz geht:

- welche Sicht welche Quelle liefert (aus `tools/list` je Sicht);
- welche Aufrufe erlaubt sind: nur lesende, mit fester Liste (OPS);
- HTML aus dem Wiki säubern, bevor der Browser es sieht.

Der Chat baut keine Logik der Hilfe oder des Wikis nach: was die Person sieht,
entscheiden Gateway (Sicht) und App (Rechte im Wiki, Zielgruppe der Hilfe).

Nur Standardbibliothek.
"""
import json
import re
from html import escape
from html.parser import HTMLParser

# Was die Lesesicht aufrufen darf, je Quelle: Kurzname -> Name des Werkzeugs.
OPS = {
    "help": {"products": "help_products", "topics": "help_topics",
             "search": "help_search", "read": "help_read"},
    "wiki": {"areas": "stores_areas", "stores": "stores_stores", "list": "stores_list",
             "read": "stores_read", "search": "stores_search", "entry": "stores_entry"},
}
# Ohne diese Werkzeuge ist eine Quelle nicht lesbar.
NEEDED = {"help": ("help_topics", "help_read"),
          "wiki": ("stores_stores", "stores_list", "stores_read")}
# Was ein Aufruf mitgeben darf; alles andere fällt weg.
ARGS = {
    "help_products": (), "help_topics": ("prefix", "product"),
    "help_search": ("query", "product", "kind", "limit"), "help_read": ("id", "section"),
    "stores_areas": (), "stores_stores": ("area", "offset"), "stores_list": ("store", "path"),
    "stores_read": ("store", "path"), "stores_search": ("store", "query", "path"),
    "stores_entry": ("store",),
}
MAX_VIEWS = 12
MAX_ARG = 400


class Refused(Exception):
    """Ein Satz für die Person."""


def classify(tool_names):
    """Was eine Sicht an Quellen trägt: {"help": {kurz: name}, "wiki": [{kurz: name}, ...]}.

    Das Gateway benennt ein Werkzeug um, wenn sein Name in der Sicht schon vergeben
    ist (`<server>_<werkzeug>`, compose.propose). Darum gilt ein Name, der genau so
    heißt oder auf `_<werkzeug>` endet; der Teil davor (Präfix) hält die Werkzeuge
    EINES Servers zusammen -- zwei Wikis in einer Sicht sind zwei Quellen.
    """
    names = [n for n in tool_names if isinstance(n, str)]
    out = {"help": None, "wiki": []}
    for kind in ("help", "wiki"):
        groups = {}
        for short, base in OPS[kind].items():
            for n in names:
                if n == base:
                    groups.setdefault("", {})[short] = n
                elif n.endswith("_" + base):
                    groups.setdefault(n[: -len(base) - 1], {})[short] = n
        found = []
        for prefix in sorted(groups):
            g = groups[prefix]
            if all(g.get(_short(kind, b)) for b in NEEDED[kind]):
                found.append(dict(g, _prefix=prefix))
        if kind == "help":
            out["help"] = found[0] if found else None
        else:
            out["wiki"] = found
    return out


def _short(kind, base):
    return next(s for s, b in OPS[kind].items() if b == base)


def sources(view_tools):
    """Aus [(gateway, sicht, [werkzeugnamen]), ...] die Quellen der Lesesicht.

    Hilfe: die erste Sicht, die sie trägt (jede Sicht mit Hilfe liefert dieselbe
    Hilfe des Mandanten). Wiki: jede Gruppe in jeder Sicht, doppelte (gleicher
    Präfix in mehreren Sichten) nur einmal."""
    help_src, wikis, seen = None, [], set()
    for gw, view, names in view_tools:
        c = classify(names)
        if c["help"]:
            if not help_src:
                help_src = {"id": "help", "gateway": gw, "view": view, "tools": _public(c["help"]),
                            "title": "Hilfe", "views": []}
            help_src["views"].append(f"{gw}/{view}")
        for g in c["wiki"]:
            # Ohne Präfix heißt das Werkzeug in jeder Sicht gleich: dasselbe Wiki, das der
            # Betreiber in mehrere Sichten gab (der häufige Fall). Zwei verschiedene Wikis
            # ohne Präfix in zwei Sichten fielen hier zusammen -- das Gateway benennt aber
            # nur innerhalb EINER Sicht um; wer zwei Wikis hat, gibt sie meist in eine.
            key = (gw, g["_prefix"])
            if key in seen:
                next(w for w in wikis if w["_key"] == key)["views"].append(f"{gw}/{view}")
                continue
            seen.add(key)
            wikis.append({"id": f"wiki:{gw}/{view}:{g['_prefix']}", "gateway": gw, "view": view,
                          "tools": _public(g), "title": "Wiki", "_name": g["_prefix"] or view,
                          "_key": key, "views": [f"{gw}/{view}"]})
    if len(wikis) > 1:
        for w in wikis:
            w["title"] = "Wiki · " + w["_name"]
    return {"help": help_src, "wiki": wikis}


def _public(g):
    return {k: v for k, v in g.items() if not k.startswith("_")}


def public(srcs):
    """Was der Browser über die Quellen erfährt: Kennung, Titel, was geht und die Sichten,
    die sie tragen (für „Dazu fragen“: ein Assistent auf einer davon kann die Seite lesen).
    Keine Werkzeugnamen."""
    rows = ([srcs["help"]] if srcs.get("help") else []) + list(srcs.get("wiki") or [])
    return [{"id": s["id"], "title": s["title"], "kind": "help" if s["id"] == "help" else "wiki",
             "ops": sorted(s["tools"]), "views": list(s.get("views") or [])} for s in rows]


def find(srcs, sid):
    """Die Quelle mit dieser Kennung oder Refused."""
    if sid == "help" and srcs.get("help"):
        return "help", srcs["help"]
    for w in srcs.get("wiki") or []:
        if w["id"] == sid:
            return "wiki", w
    raise Refused("Diese Quelle gibt es für dich nicht (mehr). Lade die Lesesicht neu.")


def call_of(kind, src, op, args):
    """(Werkzeugname, Argumente) für einen erlaubten Aufruf, sonst Refused."""
    name = (src.get("tools") or {}).get(op)
    if op not in OPS[kind] or not name:
        raise Refused(f"„{op}“ kann die Lesesicht hier nicht aufrufen.")
    base = OPS[kind][op]
    clean = {}
    for k in ARGS[base]:
        v = (args or {}).get(k)
        if v is None or v == "":
            continue
        if isinstance(v, bool) or not isinstance(v, (str, int)):
            raise Refused(f"{k}: Text oder Zahl erwartet.")
        if isinstance(v, str) and len(v) > MAX_ARG:
            raise Refused(f"{k}: höchstens {MAX_ARG} Zeichen.")
        clean[k] = v
    return name, clean


def result_doc(msgs):
    """Antwort der via-Tür auf tools/call -> (Daten, Fehlersatz). Die Werkzeuge der
    Hilfe und des Wikis antworten mit JSON im Text; anderer Text bleibt Text."""
    for m in msgs:
        if not isinstance(m, dict):
            continue
        if "error" in m:
            err = m["error"] if isinstance(m["error"], dict) else {}
            return None, str(err.get("message") or "Das Werkzeug hat abgelehnt.")
        res = m.get("result")
        if isinstance(res, dict):
            if isinstance(res.get("structuredContent"), dict) and not res.get("isError"):
                return res["structuredContent"], ""
            text = "\n".join(c.get("text", "") for c in res.get("content") or []
                             if isinstance(c, dict) and c.get("type") == "text")
            if res.get("isError"):
                return None, text.strip() or "Das Werkzeug meldet einen Fehler."
            try:
                return json.loads(text), ""
            except ValueError:
                return {"text": text}, ""
    return None, "Keine Antwort des Werkzeugs."


def tidy(kind, op, data):
    """Was der Browser bekommt: Wiki-HTML gesäubert, sonst unverändert."""
    if kind == "wiki" and op in ("read", "entry") and isinstance(data, dict) \
            and data.get("format") == "html":
        data = dict(data, text=clean_html(str(data.get("text") or "")))
    return data


# ------------------------------------------------------------------ HTML säubern

KEEP = {"p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "strong", "b",
        "em", "i", "u", "s", "del", "sub", "sup", "code", "pre", "blockquote", "table", "thead",
        "tbody", "tfoot", "tr", "th", "td", "caption", "a", "span", "div", "dl", "dt", "dd",
        "details", "summary", "mark", "small", "figure", "figcaption"}
VOID = {"br", "hr"}
# Mit Inhalt verworfen: was ausführt, lädt oder ein Formular ist.
DROP = {"script", "style", "iframe", "object", "embed", "noscript", "template", "svg", "math",
        "form", "input", "button", "select", "textarea", "frame", "frameset", "link", "meta",
        "base", "audio", "video", "canvas", "head", "title"}
CELL_ATTRS = ("colspan", "rowspan")
SAFE_HREF = re.compile(r"^(https?://|mailto:|#)", re.I)


class _Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.stack, self.skip = [], [], 0

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag in DROP:
                self.skip += 1
            return
        if tag in DROP:
            self.skip = 1
            return
        if tag == "img":
            alt = dict(attrs).get("alt") or ""
            self.out.append('<span class="rimg">[Bild' + (": " + escape(alt) if alt else "")
                            + " – im Wiki ansehen]</span>")
            return
        if tag not in KEEP:
            return
        keep = []
        a = dict(attrs)
        if tag == "a":
            href = (a.get("href") or "").strip()
            if SAFE_HREF.match(href):
                keep.append(f'href="{escape(href)}"')
                if not href.startswith("#"):
                    keep.append('target="_blank" rel="noopener noreferrer"')
        if tag in ("td", "th"):
            for k in CELL_ATTRS:
                if (a.get(k) or "").isdigit():
                    keep.append(f'{k}="{a[k]}"')
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6") and re.match(r"^[A-Za-z][\w-]{0,80}$", a.get("id") or ""):
            keep.append(f'id="{a["id"]}"')
        self.out.append("<" + tag + ("" if not keep else " " + " ".join(keep)) + ">")
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack and self.stack[-1] == tag and tag in KEEP:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.skip:
            if tag in DROP:
                self.skip -= 1
            return
        if tag not in KEEP or tag in VOID or tag not in self.stack:
            return
        while self.stack:
            t = self.stack.pop()
            self.out.append(f"</{t}>")
            if t == tag:
                break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(escape(data, quote=False))

    def close(self):
        super().close()
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")


def clean_html(html):
    """Nur eine feste Liste von Tags, keine Attribute außer href (http, https, mailto, #),
    colspan/rowspan und Überschrift-ids. Bilder werden zu einem Hinweis: sie lägen am Wiki
    und brauchten dessen Anmeldung."""
    p = _Cleaner()
    p.feed(html or "")
    p.close()
    return "".join(p.out)
