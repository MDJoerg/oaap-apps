"""Das Modell einer Seite: Design, Seiten, Bausteine (I-84, Prototyp).

Alles ist ein JSON-Dokument (`site.json`). Jede Änderung ist eine Operation
(`apply`), die das Dokument prüft und eine neue Fassung zurückgibt; ungültige
Eingaben werden mit einem Satz abgelehnt (`OpError`), nie still verändert.
Nur Standardbibliothek, kennt weder HTTP noch Dateien.
"""
import copy
import re
import secrets

TEXT_MAX = 8000
LINE_MAX = 200
ITEMS_MAX = 60
BLOCKS_MAX = 40
PAGES_MAX = 30

FONTS = {
    "modern": ("Modern", "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"),
    "klassisch": ("Klassisch", "Georgia, 'Iowan Old Style', 'Palatino Linotype', Palatino, serif"),
    "kraeftig": ("Kräftig", "'Avenir Next', Avenir, 'Trebuchet MS', 'Segoe UI', system-ui, sans-serif"),
}
PRESETS = [  # Name, Hauptfarbe, Akzent
    ("Vereinsblau", "#1d4ed8", "#f59e0b"),
    ("Waldgrün", "#166534", "#ca8a04"),
    ("Weinrot", "#9f1239", "#0f766e"),
    ("Anthrazit", "#1f2937", "#ea580c"),
    ("Petrol", "#0f766e", "#f59e0b"),
    ("Terrakotta", "#9a3412", "#65a30d"),
    ("Aubergine", "#6b21a8", "#f43f5e"),
    ("Nachtblau", "#1e3b8f", "#06b6d4"),
]
# 0.5.0: Stile (Odoo „Layouts“). Ein Stil legt Schrift, Formen, Kopfzeile und die
# Art des großen Kopfes fest; die Farben bleiben die eigenen.
STYLES = {
    "klar": {"label": "Klar", "hint": "Hell, aufgeräumt, modern", "font": "modern", "hero": "full",
             "cta": "color"},
    "warm": {"label": "Warm", "hint": "Weiche Formen, Serifen, freundlich", "font": "modern", "hero": "split",
             "cta": "color"},
    "kraeftig": {"label": "Kräftig", "hint": "Große Schrift, starke Farben", "font": "kraeftig", "hero": "full",
                 "cta": "color"},
    "elegant": {"label": "Elegant", "hint": "Viel Weißraum, feine Linien", "font": "klassisch", "hero": "center",
                "cta": "light"},
}

# Felder je Baustein: Name → Art. line = eine Zeile, text = Absätze, link = Adresse,
# image = Bild, items = Liste mit eigenen Feldern, choice = feste Auswahl.
ITEM_FIELDS = {
    "events": {"date": "date", "time": "line", "title": "line", "place": "line"},
    "cards": {"name": "line", "role": "line", "image": "image"},
    "sponsors": {"name": "line", "link": "link", "image": "image"},
    # 0.5.0
    "features": {"icon": "line", "title": "line", "text": "text"},
    "gallery": {"image": "image", "caption": "line"},
    "faq": {"question": "line", "answer": "text"},
    "pricing": {"name": "line", "price": "line", "note": "line", "features": "text"},
    "hours": {"days": "line", "time": "line"},
    "stats": {"value": "line", "label": "line"},
    "quotes": {"text": "text", "name": "line", "role": "line", "stars": "stars"},
    "news": {"date": "date", "title": "line", "text": "text"},
}
BLOCKS = {
    "hero": {"label": "Kopf mit Bild", "hint": "Großer Titel, kurzer Satz, Knopf",
             "fields": {"title": "line", "text": "text", "button_text": "line", "button_link": "link",
                        "image": "image"}},
    "text_image": {"label": "Text mit Bild", "hint": "Absatz neben einem Bild",
                   "fields": {"title": "line", "text": "text", "image": "image", "image_side": "choice"}},
    "text": {"label": "Text", "hint": "Überschrift und Absätze",
             "fields": {"title": "line", "text": "text"}},
    "events": {"label": "Termine", "hint": "Spiele, Feste, Training",
               "fields": {"title": "line", "items": "items"}},
    "cards": {"label": "Personen", "hint": "Mannschaft, Vorstand, Team",
              "fields": {"title": "line", "items": "items"}},
    "sponsors": {"label": "Sponsoren", "hint": "Logos mit Link",
                 "fields": {"title": "line", "items": "items"}},
    "cta": {"label": "Aufruf", "hint": "Mitmachen, Probetraining, Spenden",
            "fields": {"title": "line", "text": "text", "button_text": "line", "button_link": "link"}},
    "contact": {"label": "Kontakt", "hint": "Adresse, Mail, Telefon, Zeiten",
                "fields": {"title": "line", "text": "text", "address": "text", "email": "line",
                           "phone": "line", "hours": "text"}},
    # 0.5.0: die Bausteine, die Odoo und andere Baukästen mitbringen
    "features": {"label": "Angebote", "hint": "Leistungen, Schwerpunkte, Kurse",
                 "fields": {"title": "line", "text": "text", "items": "items"}},
    "gallery": {"label": "Bildergalerie", "hint": "Fotos vom Fest, Referenzen",
                "fields": {"title": "line", "items": "items"}},
    "faq": {"label": "Fragen", "hint": "Häufige Fragen, zum Aufklappen",
            "fields": {"title": "line", "items": "items"}},
    "pricing": {"label": "Preise", "hint": "Beiträge, Tarife, Speisekarte",
                "fields": {"title": "line", "text": "text", "items": "items"}},
    "hours": {"label": "Zeiten", "hint": "Öffnungs-, Sprech-, Trainingszeiten",
              "fields": {"title": "line", "items": "items", "note": "text"}},
    "stats": {"label": "Zahlen", "hint": "Mitglieder, Jahre, Projekte",
              "fields": {"title": "line", "items": "items"}},
    # 0.7.0: collect = Besucher dürfen selbst eine Stimme abgeben; sie wird ein Vorgang
    # (queue wie beim Formular) und erscheint erst, wenn die Administration sie freigibt.
    "quotes": {"label": "Stimmen", "hint": "Was andere über uns sagen, mit Sternen",
               "fields": {"title": "line", "items": "items", "collect": "flag", "queue": "queue"}},
    "news": {"label": "Neuigkeiten", "hint": "Berichte und Meldungen",
             "fields": {"title": "line", "items": "items"}},
    # 0.3.0: was ein Besucher abschickt, wird ein Vorgang im Mandanten (queue = Eingang
    # der App „Vorgänge“, leer = deren Standard-Eingang).
    "form": {"label": "Kontaktformular", "hint": "Nachricht wird ein Vorgang",
             "fields": {"title": "line", "text": "text", "button_text": "line", "thanks": "text",
                        "queue": "queue"}},
    # 0.11.0 (RFC-0152 Stufe 3): das Startformular eines Prozesses der App „Vorgänge“.
    # `process` = Kennung; die Feldliste holt die App beim Veröffentlichen und friert sie
    # im veröffentlichten Baustein ein (`form`), die Seite sieht das Modell nie.
    "process": {"label": "Prozessformular", "hint": "Startet einen Prozess der Vorgänge",
                "fields": {"title": "line", "text": "text", "button_text": "line", "thanks": "text",
                           "process": "process", "queue": "queue"}},
}
CHOICES = {"image_side": ("right", "left")}
# 0.5.0: Ansichten je Baustein (Odoo „Optionen“), die erste ist der Standard.
VARIANTS = {
    "hero": (("full", "Bild groß"), ("split", "Geteilt"), ("center", "Mittig")),
    "features": (("tiles", "Kacheln"), ("list", "Liste")),
    "cards": (("round", "Fotos rund"), ("square", "Fotos eckig")),
    "gallery": (("grid", "Raster"), ("mosaic", "Mosaik")),
    "pricing": (("cards", "Karten"), ("list", "Liste wie eine Speisekarte")),
    "stats": (("light", "Hell"), ("color", "Farbig")),
    "quotes": (("cards", "Karten"), ("big", "Groß, eine Spalte")),
    "cta": (("color", "Farbig"), ("light", "Hell")),
}
# Hintergrund eines Abschnitts; Kopf und Aufruf haben ihren eigenen.
BGS = (("", "Weiß"), ("soft", "Hell"), ("tint", "Farbton"), ("dark", "Dunkel"))
NO_BG = ("hero", "cta")
BLANK_ITEMS = {"features": 3, "stats": 3, "gallery": 3, "pricing": 3, "quotes": 2, "hours": 2, "faq": 2}
IGNORE_EMPTY = ("link", "icon")    # zählen nicht als Inhalt
# Beispielangaben aus den Vorlagen (templates.py), die ersetzt werden müssen
SAMPLE_MARKERS = ("Musterstraße", "Vorname Nachname", "beispiel.de", "Ihr Unterstützer", "Ihr Partner")
LEGAL = ("impressum", "datenschutz")
SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
IMG_RE = re.compile(r"^[a-f0-9]{16}(?:-s)?\.(?:webp|jpg|png)$")
QUEUE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")   # wie QUEUE_ID in vorgaenge
PROCESS_RE = re.compile(r"^[a-z][a-z0-9-]{0,39}$")   # wie prozess.KEY in vorgaenge
VERIFY_RE = re.compile(r"^[A-Za-z0-9_-]{8,100}$")

# 0.6.0 Sichtbarkeit: wer die Seite finden und lesen darf. Gilt ab dem nächsten
# Veröffentlichen (robots.txt, llms.txt, Kopf der Seiten).
AI_MODES = (("yes", "Ja, gern", "KI-Assistenten dürfen die Seite lesen, nennen und daraus lernen."),
            ("answers", "Nur für Antworten", "Antworten mit Link auf Ihre Seite ja – zum Trainieren nein."),
            ("no", "Nein", "Bekannte KI-Dienste werden ausgesperrt."))
VISIBILITY = {"search": True, "ai": "yes", "share_image": None, "indexnow": False, "indexnow_key": "",
              "verify_google": "", "verify_bing": ""}


class OpError(ValueError):
    """Eine abgelehnte Änderung; der Text geht so an die Person."""


def new_id():
    return secrets.token_hex(4)


def sample_item(kind):
    return {f: (None if art == "image" else "") for f, art in ITEM_FIELDS[kind].items()}


def variant(b):
    """Die Ansicht eines Bausteins (ältere Bausteine haben keine: die erste)."""
    vs = VARIANTS.get(b.get("type"))
    if not vs:
        return ""
    return b.get("variant") if b.get("variant") in dict(vs) else vs[0][0]


def new_block(kind):
    if kind not in BLOCKS:
        raise OpError(f"Unbekannter Baustein: {kind}")
    b = {"id": new_id(), "type": kind}
    for f, art in BLOCKS[kind]["fields"].items():
        b[f] = ([sample_item(kind) for _ in range(BLANK_ITEMS.get(kind, 1))] if art == "items"
                else None if art == "image" else CHOICES[f][0] if art == "choice"
                else False if art == "flag" else "")
    if kind in VARIANTS:
        b["variant"] = VARIANTS[kind][0][0]
    if kind == "features":
        for it, icon in zip(b["items"], ("★", "✓", "♥")):
            it["icon"] = icon
    if kind == "form":       # sofort brauchbar, alles bleibt änderbar
        b.update(title="Schreiben Sie uns", button_text="Nachricht senden",
                 thanks="Danke! Ihre Nachricht ist angekommen. Wir melden uns bald.")
    if kind == "process":
        b.update(title="Ihre Anfrage", button_text="Absenden",
                 thanks="Danke! Ihre Anfrage ist angekommen und wird bearbeitet.")
    return b


def empty_site(name="Unser Verein"):
    home = {"slug": "", "title": "Startseite", "description": "", "in_menu": True, "blocks": [
        dict(new_block("hero"), title=name, text="Schön, dass Sie da sind.", button_text="Kontakt",
             button_link="#kontakt"),
        dict(new_block("text_image"), title="Über uns"),
        dict(new_block("events"), title="Nächste Termine"),
        dict(new_block("contact"), title="Kontakt"),
    ]}
    return {"v": 1, "rev": 1,
            "design": {"site_name": name, "primary": PRESETS[0][1], "accent": PRESETS[0][2],
                       "font": "modern", "logo": None, "footer": "", "style": "klar"},
            "visibility": dict(VISIBILITY),
            "pages": [home,
                      {"slug": "impressum", "title": "Impressum", "description": "", "in_menu": False,
                       "blocks": [dict(new_block("text"), title="Impressum",
                                       text="Angaben gemäß § 5 DDG:\n\nName des Vereins\nStraße Nr.\nPLZ Ort\n\n"
                                            "Vertreten durch: …\nRegistergericht: …, VR …")]},
                      {"slug": "datenschutz", "title": "Datenschutz", "description": "", "in_menu": False,
                       "blocks": [dict(new_block("text"), title="Datenschutzerklärung",
                                       text="Diese Seite setzt keine Cookies und bindet keine fremden "
                                            "Dienste ein. …\n\nKontaktformular: Was Sie über das "
                                            "Formular senden (Name, E-Mail, Telefon, Nachricht), "
                                            "speichern wir nur, um Ihre Anfrage zu bearbeiten. …")]}],
            "published": None}


# ----------------------------------------------------------------- Prüfen
def clean_line(v):
    if v is None:
        return ""
    if not isinstance(v, str):
        raise OpError("Text erwartet.")
    v = v.replace("\r", "").replace("\n", " ").strip()
    if len(v) > LINE_MAX:
        raise OpError(f"Höchstens {LINE_MAX} Zeichen in einer Zeile.")
    return v


def clean_text(v):
    if v is None:
        return ""
    if not isinstance(v, str):
        raise OpError("Text erwartet.")
    v = v.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    v = re.sub(r"\n{3,}", "\n\n", v).strip()
    if len(v) > TEXT_MAX:
        raise OpError(f"Höchstens {TEXT_MAX} Zeichen.")
    return v


def clean_link(v):
    v = clean_line(v)
    if not v:
        return ""
    low = v.lower()
    if low.startswith(("http://", "https://", "mailto:", "tel:", "#", "/")):
        if low.startswith("//"):
            raise OpError("Adresse bitte mit https:// angeben.")
        return v
    if SLUG_RE.match(v):          # Name einer eigenen Seite
        return "/" + v + "/"
    if "." in v and " " not in v and ":" not in v:
        return "https://" + v
    raise OpError("Eine Adresse beginnt mit https://, mailto:, tel:, / oder #.")


def clean_date(v):
    v = clean_line(v)
    if v and not DATE_RE.match(v):
        raise OpError("Datum bitte als JJJJ-MM-TT.")
    return v


def clean_image(v):
    if v in (None, "", {}):
        return None
    if not isinstance(v, dict):
        raise OpError("Bild erwartet.")
    src, small = v.get("src") or "", v.get("src_small") or ""
    if not IMG_RE.match(src) or (small and not IMG_RE.match(small)):
        raise OpError("Unbekanntes Bild.")
    try:
        w, h = int(v.get("w") or 0), int(v.get("h") or 0)
    except (TypeError, ValueError):
        raise OpError("Bildmaße fehlen.")
    if not (0 < w <= 4000 and 0 < h <= 4000):
        raise OpError("Bildmaße fehlen.")
    return {"src": src, "src_small": small or src, "w": w, "h": h, "alt": clean_line(v.get("alt"))}


def clean_flag(v):
    if v in (True, False):
        return v
    if v in ("1", "true", 1):
        return True
    if v in ("0", "false", "", 0, None):
        return False
    raise OpError("Ungültige Angabe (ja oder nein).")


def clean_stars(v):
    """"" = ohne Sterne, sonst "1" bis "5"."""
    v = str(v if v is not None else "").strip()
    if v in ("", "0"):
        return ""
    if v not in ("1", "2", "3", "4", "5"):
        raise OpError("Sterne: 1 bis 5 oder keine.")
    return v


def clean_process(v):
    v = clean_line(v)
    if v and not PROCESS_RE.match(v):
        raise OpError("Unbekannter Prozess.")
    return v


def clean_queue(v):
    v = clean_line(v)
    if v and not QUEUE_RE.match(v):
        raise OpError("Unbekannter Eingang.")
    return v


CLEAN = {"line": clean_line, "text": clean_text, "link": clean_link, "date": clean_date,
         "image": clean_image, "queue": clean_queue, "process": clean_process, "flag": clean_flag, "stars": clean_stars}


# --------------------------------------------------------------- Zugriff
def page_of(site, slug):
    for p in site["pages"]:
        if p["slug"] == (slug or ""):
            return p
    raise OpError("Diese Seite gibt es nicht (mehr).")


def block_of(page, bid):
    for b in page["blocks"]:
        if b["id"] == bid:
            return b
    raise OpError("Diesen Baustein gibt es nicht (mehr).")


def set_path(block, path, value):
    """path: 'title' oder 'items.3.name'. Prüft nach der Art des Feldes."""
    parts = str(path or "").split(".")
    spec = BLOCKS[block["type"]]["fields"]
    if parts == ["variant"]:
        if value not in dict(VARIANTS.get(block["type"]) or ()):
            raise OpError("Diese Ansicht gibt es für den Baustein nicht.")
        block["variant"] = value
        return
    if parts == ["bg"]:
        if block["type"] in NO_BG or value not in dict(BGS):
            raise OpError("Ungültiger Hintergrund.")
        block["bg"] = value
        return
    if len(parts) == 1:
        f = parts[0]
        art = spec.get(f)
        if art is None or art == "items":
            raise OpError("Dieses Feld gibt es nicht.")
        if art == "choice":
            if value not in CHOICES[f]:
                raise OpError("Ungültige Auswahl.")
            block[f] = value
        else:
            block[f] = CLEAN[art](value)
        return
    if len(parts) == 3 and parts[0] == "items" and spec.get("items") == "items":
        try:
            i = int(parts[1])
            item = block["items"][i]
        except (ValueError, IndexError):
            raise OpError("Diesen Eintrag gibt es nicht (mehr).")
        art = ITEM_FIELDS[block["type"]].get(parts[2])
        if art is None:
            raise OpError("Dieses Feld gibt es nicht.")
        item[parts[2]] = CLEAN[art](value)
        return
    raise OpError("Dieses Feld gibt es nicht.")


def _index(n, at, size):
    if at in (None, "end"):
        return size
    try:
        return max(0, min(int(at), size))
    except (TypeError, ValueError):
        raise OpError("Ungültige Position.")


# ------------------------------------------------------------ Operationen
def apply(site, op):
    """Gibt eine geänderte Kopie zurück; `site` bleibt unberührt."""
    s = copy.deepcopy(site)
    kind = op.get("op")
    fn = OPS.get(kind)
    if not fn:
        raise OpError(f"Unbekannte Änderung: {kind}")
    fn(s, op)
    s["rev"] = int(s.get("rev") or 0) + 1
    return s


def op_set_field(s, op):
    b = block_of(page_of(s, op.get("page")), op.get("block"))
    set_path(b, op.get("path"), op.get("value"))


def op_add_block(s, op):
    p = page_of(s, op.get("page"))
    if len(p["blocks"]) >= BLOCKS_MAX:
        raise OpError(f"Höchstens {BLOCKS_MAX} Bausteine je Seite.")
    b = new_block(op.get("type"))
    p["blocks"].insert(_index(None, op.get("at"), len(p["blocks"])), b)
    op["_new"] = b["id"]


def op_move_block(s, op):
    p = page_of(s, op.get("page"))
    b = block_of(p, op.get("block"))
    old = p["blocks"].index(b)
    to = _index(None, op.get("to"), len(p["blocks"]))
    p["blocks"].pop(old)
    if to > old:
        to -= 1
    p["blocks"].insert(min(to, len(p["blocks"])), b)


def op_delete_block(s, op):
    p = page_of(s, op.get("page"))
    b = block_of(p, op.get("block"))
    if p["slug"] in LEGAL and len(p["blocks"]) == 1:
        raise OpError("Impressum und Datenschutz brauchen mindestens einen Baustein.")
    p["blocks"].remove(b)


def op_duplicate_block(s, op):
    p = page_of(s, op.get("page"))
    if len(p["blocks"]) >= BLOCKS_MAX:
        raise OpError(f"Höchstens {BLOCKS_MAX} Bausteine je Seite.")
    b = block_of(p, op.get("block"))
    c = copy.deepcopy(b)
    c["id"] = new_id()
    p["blocks"].insert(p["blocks"].index(b) + 1, c)


def _items(s, op):
    b = block_of(page_of(s, op.get("page")), op.get("block"))
    if "items" not in b:
        raise OpError("Dieser Baustein hat keine Einträge.")
    return b


def op_add_item(s, op):
    b = _items(s, op)
    if len(b["items"]) >= ITEMS_MAX:
        raise OpError(f"Höchstens {ITEMS_MAX} Einträge.")
    b["items"].append(sample_item(b["type"]))


def op_delete_item(s, op):
    b = _items(s, op)
    try:
        b["items"].pop(int(op.get("index")))
    except (TypeError, ValueError, IndexError):
        raise OpError("Diesen Eintrag gibt es nicht (mehr).")


def op_put_item(s, op):
    """Einen Eintrag mit mehreren Feldern auf einmal: `index` fehlt = neu (ein leerer
    Eintrag, wie ihn ein neuer Baustein mitbringt, wird dabei ersetzt). Für die MCP-Tür."""
    b = _items(s, op)
    values = op.get("values") if isinstance(op.get("values"), dict) else {}
    fields = ITEM_FIELDS[b["type"]]
    unknown = set(values) - set(fields)
    if unknown:
        raise OpError("Unbekannte Felder: " + ", ".join(sorted(unknown)))
    if op.get("index") is None:
        blank = next((i for i, it in enumerate(b["items"]) if not any(it.values())), None)
        if blank is None:
            if len(b["items"]) >= ITEMS_MAX:
                raise OpError(f"Höchstens {ITEMS_MAX} Einträge.")
            b["items"].append(sample_item(b["type"]))
            blank = len(b["items"]) - 1
        i = blank
    else:
        try:
            i = int(op["index"])
            b["items"][i]
        except (TypeError, ValueError, IndexError):
            raise OpError("Diesen Eintrag gibt es nicht (mehr).")
    item = dict(b["items"][i])
    for k, v in values.items():
        item[k] = CLEAN[fields[k]](v)
    b["items"][i] = item
    op["_index"] = i


def op_move_item(s, op):
    b = _items(s, op)
    try:
        i, d = int(op.get("index")), int(op.get("by"))
        j = i + (1 if d > 0 else -1)
        if not (0 <= i < len(b["items"]) and 0 <= j < len(b["items"])):
            return
    except (TypeError, ValueError):
        raise OpError("Ungültige Position.")
    b["items"][i], b["items"][j] = b["items"][j], b["items"][i]


def op_set_page(s, op):
    p = page_of(s, op.get("page"))
    if "title" in op:
        t = clean_line(op["title"])
        if not t:
            raise OpError("Eine Seite braucht einen Namen.")
        p["title"] = t
    if "description" in op:
        p["description"] = clean_line(op["description"])
    if "in_menu" in op and p["slug"]:
        p["in_menu"] = bool(op["in_menu"])
    if "slug" in op and p["slug"] and p["slug"] not in LEGAL:
        new = clean_line(op["slug"]).lower()
        if not SLUG_RE.match(new):
            raise OpError("Adresse: nur a–z, 0–9 und Bindestrich, höchstens 40 Zeichen.")
        if new != p["slug"] and any(q["slug"] == new for q in s["pages"]):
            raise OpError("Diese Adresse hat schon eine andere Seite.")
        if new in ("edit", "img", "healthz", "sitemap.xml", "robots.txt", "llms.txt"):
            raise OpError("Diese Adresse ist reserviert.")
        p["slug"] = new
        op["_slug"] = new


def slugify(title):
    t = title.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(a, b)
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:40].strip("-")
    return t or "seite"


def op_add_page(s, op):
    if len(s["pages"]) >= PAGES_MAX:
        raise OpError(f"Höchstens {PAGES_MAX} Seiten.")
    title = clean_line(op.get("title"))
    if not title:
        raise OpError("Eine Seite braucht einen Namen.")
    base = slugify(title)
    slug, n = base, 2
    taken = {p["slug"] for p in s["pages"]} | {"edit", "img"}
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    page = {"slug": slug, "title": title, "description": "", "in_menu": True,
            "blocks": [dict(new_block("text"), title=title)]}
    # vor Impressum/Datenschutz einsortieren
    at = next((i for i, p in enumerate(s["pages"]) if p["slug"] in LEGAL), len(s["pages"]))
    s["pages"].insert(at, page)
    op["_slug"] = slug


def op_delete_page(s, op):
    p = page_of(s, op.get("page"))
    if not p["slug"] or p["slug"] in LEGAL:
        raise OpError("Startseite, Impressum und Datenschutz bleiben immer.")
    s["pages"].remove(p)


def op_move_page(s, op):
    p = page_of(s, op.get("page"))
    i = s["pages"].index(p)
    j = i + (1 if int(op.get("by") or 0) > 0 else -1)
    if i == 0 or j <= 0 or j >= len(s["pages"]):
        return
    s["pages"][i], s["pages"][j] = s["pages"][j], s["pages"][i]


def op_set_design(s, op):
    d = s["design"]
    if "site_name" in op:
        n = clean_line(op["site_name"])
        if not n:
            raise OpError("Die Seite braucht einen Namen.")
        d["site_name"] = n
    for k in ("primary", "accent"):
        if k in op:
            if not COLOR_RE.match(str(op[k] or "")):
                raise OpError("Farbe bitte als #RRGGBB.")
            d[k] = op[k].lower()
    if "style" in op:
        if op["style"] not in STYLES:
            raise OpError("Unbekannter Stil.")
        d["style"] = op["style"]
        if "font" not in op:               # der Stil bringt seine Schrift mit
            d["font"] = STYLES[op["style"]]["font"]
    if "font" in op:
        if op["font"] not in FONTS:
            raise OpError("Unbekannte Schrift.")
        d["font"] = op["font"]
    if "logo" in op:
        d["logo"] = clean_image(op["logo"])
    if "footer" in op:
        d["footer"] = clean_line(op["footer"])


def vis(site):
    """Die Sichtbarkeit mit Vorgaben (Seiten vor 0.6.0 haben keine)."""
    return dict(VISIBILITY, **(site.get("visibility") or {}))


def clean_verify(v):
    """Bestätigungscode der Search Console / Bing: der Code oder das ganze
    <meta …>-Schnipsel, aus dem der Code genommen wird."""
    v = clean_line(v)
    m = re.search(r'content\s*=\s*["\']([^"\']*)["\']', v)
    if m:
        v = m.group(1).strip()
    if v and not VERIFY_RE.match(v):
        raise OpError("Der Bestätigungscode besteht nur aus Buchstaben, Ziffern, - und _ "
                      "(oder fügen Sie das ganze <meta …>-Schnipsel ein).")
    return v


def op_set_visibility(s, op):
    v = vis(s)
    if "search" in op:
        v["search"] = bool(op["search"])
    if "ai" in op:
        if op["ai"] not in [m[0] for m in AI_MODES]:
            raise OpError("Unbekannte Einstellung für KI-Dienste.")
        v["ai"] = op["ai"]
    if "share_image" in op:
        v["share_image"] = clean_image(op["share_image"])
    if "indexnow" in op:
        v["indexnow"] = bool(op["indexnow"])
        if v["indexnow"] and not v["indexnow_key"]:
            v["indexnow_key"] = secrets.token_hex(16)     # bleibt, auch wenn man es wieder ausschaltet
    for k in ("verify_google", "verify_bing"):
        if k in op:
            v[k] = clean_verify(op[k])
    s["visibility"] = v


OPS = {"set_field": op_set_field, "add_block": op_add_block, "move_block": op_move_block,
       "delete_block": op_delete_block, "duplicate_block": op_duplicate_block,
       "add_item": op_add_item, "delete_item": op_delete_item, "move_item": op_move_item,
       "put_item": op_put_item,
       "set_page": op_set_page, "add_page": op_add_page, "delete_page": op_delete_page,
       "move_page": op_move_page, "set_design": op_set_design,
       "set_visibility": op_set_visibility}


def images_in(site):
    """Alle Bilddateien, die das Dokument nennt (für das Veröffentlichen)."""
    out = set()

    def take(img):
        if img:
            out.add(img["src"])
            out.add(img["src_small"])
    take(site["design"].get("logo"))
    take(vis(site)["share_image"])
    for p in site["pages"]:
        for b in p["blocks"]:
            take(b.get("image"))
            for it in b.get("items") or []:
                take(it.get("image"))
    return out
