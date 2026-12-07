"""Die Regeln des Sortiments ohne Ein- und Ausgabe (RFC-0123 §3) -- von der App
und den Tests benutzt.

Ein Artikel hat Versionen `draft -> released -> withdrawn`. Bestellbar ist die
höchste freigegebene Version, solange der Artikel nicht zurückgezogen ist. Eine
Version beschreibt, was der Kunde sieht und was beim Bestellen geprüft wird:

    key, title, text, class (A|B|C), effect (create), route (instant|service),
    under       Artikel (oder "account"), unter deren Knoten bestellt werden darf
    fields      [{key, label, type, required, change, unique}]
    max_per_context, contact (Ansprechpartner: Einladung und Zuständigkeit)
    quote_required  ob der Dienstleister erst ein Angebot macht (§6)
    queue       für Leistungen: der Eingang des Teams in `vorgaenge` (§8.4)

Stufe 1 kannte nur Datenartikel (class C, route instant); Stufe 2 bringt
Leistungen (class B, route service), die als Bündel an einen Vorgang gehen.
Waren (A) kommen mit Stufe 3.
"""
import re

KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
FIELD_TYPES = ("text", "email", "int", "date", "choice")
CHANGE = ("free", "by_article", "fixed")
CLASSES = ("A", "B", "C")
ACCOUNT = "account"            # der Wurzelknoten eines Kontos ist kein Artikel
QUEUE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


class Bad(ValueError):
    """Ein Satz, den die Seite zeigt."""


def field_lines(text):
    """Felder aus der Eingabe „kennung|Bezeichnung|typ|pflicht|änderung|eindeutig“,
    eine Zeile je Feld; typ choice nimmt die Werte nach „=“: choice=a,b."""
    out, seen = [], set()
    for n, line in enumerate((text or "").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        p = [x.strip() for x in line.split("|")]
        p += [""] * (6 - len(p))
        key, label, typ, req, change, uniq = p[:6]
        values = []
        if typ.startswith("choice="):
            values = [v.strip() for v in typ[7:].split(",") if v.strip()]
            typ = "choice"
        typ = typ or "text"
        if not KEY_RE.match(key):
            raise Bad(f"Zeile {n}: „{key}“ ist keine Feldkennung (klein, a–z, 0–9, _).")
        if key in seen:
            raise Bad(f"Zeile {n}: das Feld „{key}“ gibt es schon.")
        if typ not in FIELD_TYPES:
            raise Bad(f"Zeile {n}: Typ „{typ}“ gibt es nicht ({', '.join(FIELD_TYPES)}).")
        if typ == "choice" and not values:
            raise Bad(f"Zeile {n}: eine Auswahl braucht Werte, z. B. choice=a,b.")
        change = change or "free"
        if change not in CHANGE:
            raise Bad(f"Zeile {n}: Änderung „{change}“ gibt es nicht ({', '.join(CHANGE)}).")
        seen.add(key)
        f = {"key": key, "label": label or key, "type": typ,
             "required": req.lower() in ("ja", "j", "yes", "y", "pflicht", "1"),
             "change": change, "unique": uniq.lower() in ("ja", "j", "yes", "y", "1")}
        if values:
            f["values"] = values
        out.append(f)
    return out


def field_text(fields):
    rows = []
    for f in fields or []:
        typ = f["type"] + ("=" + ",".join(f.get("values") or []) if f["type"] == "choice" else "")
        rows.append("|".join([f["key"], f.get("label") or f["key"], typ,
                              "ja" if f.get("required") else "nein", f.get("change") or "free",
                              "ja" if f.get("unique") else "nein"]))
    return "\n".join(rows)


def check_version(v, known_keys):
    """Wirft Bad, wenn eine Version nicht freigegeben werden kann."""
    if not (v.get("title") or "").strip():
        raise Bad("Ein Artikel braucht einen Titel.")
    if v.get("class") not in CLASSES:
        raise Bad("Klasse ist A (Ware), B (Leistung) oder C (Datenobjekt).")
    if v.get("class") == "A":
        raise Bad("Waren (Klasse A) kommen mit Stufe 3; heute gibt es Leistungen (B) und "
                  "Datenobjekte (C).")
    if v.get("class") == "B":
        if not QUEUE_RE.match(v.get("queue") or ""):
            raise Bad("Eine Leistung braucht den Eingang des Teams in den Vorgängen "
                      "(klein, a–z, 0–9, - und _).")
        if v.get("contact"):
            raise Bad("Ein Ansprechpartner ist ein Datenobjekt (Klasse C), keine Leistung.")
    under = v.get("under") or []
    if not under:
        raise Bad("„Bestellbar unter“ nennt mindestens einen Artikel oder „account“.")
    wrong = [u for u in under if u != ACCOUNT and u not in known_keys]
    if wrong:
        raise Bad("Unbekannt unter „Bestellbar unter“: " + ", ".join(wrong) + ".")
    if v.get("contact"):
        keys = {f["key"] for f in v.get("fields") or []}
        if not {"name", "email"} <= keys:
            raise Bad("Ein Ansprechpartner-Artikel braucht die Felder „name“ und „email“.")
    m = v.get("max_per_context")
    if m not in (None, "") and (not isinstance(m, int) or m < 1):
        raise Bad("„Höchstens je Kontext“ ist eine Zahl ab 1 oder leer.")


def current(article):
    """Die bestellbare Version: höchste freigegebene, solange nicht zurückgezogen."""
    if article.get("withdrawn"):
        return None
    rel = [v for v in article.get("versions") or [] if v.get("state") == "released"]
    return max(rel, key=lambda v: v["version"]) if rel else None


def quote_default(cls):
    """§6: Datenobjekte ohne Angebot, Waren und Leistungen mit."""
    return cls in ("A", "B")


def spec(article, v):
    """Was in den Zwilling gespiegelt wird und was bestand liest."""
    q = v.get("quote_required")
    return {"key": article["key"], "version": v["version"], "title": v["title"],
            "text": v.get("text") or "", "class": v["class"], "effect": "create",
            "route": "service" if v["class"] == "B" else "instant",
            "under": v.get("under") or [], "fields": v.get("fields") or [],
            "max_per_context": v.get("max_per_context"), "contact": bool(v.get("contact")),
            "quote_required": quote_default(v["class"]) if q is None else bool(q),
            "queue": (v.get("queue") or "") if v["class"] == "B" else "",
            "context_from": "handed_over"}


ROLE_FIELD = {"key": "rolle", "label": "Rolle", "type": "choice", "required": True,
              "change": "free", "unique": False, "values": ["responsible", "account_admin"]}


def seed():
    """Die Datenartikel der Stufe 1 (RFC-0123 §11), alle freigegeben."""
    def a(key, title, text, under, fields, **kw):
        return {"key": key, "withdrawn": False, "versions": [dict(
            {"version": 1, "state": "released", "title": title, "text": text, "class": "C",
             "under": under, "fields": fields, "max_per_context": None, "contact": False}, **kw)]}

    def f(key, label, typ="text", required=False, change="free", unique=False):
        return {"key": key, "label": label, "type": typ, "required": required,
                "change": change, "unique": unique}
    return [
        a("standort", "Standort", "Ein Standort des Kunden mit eigener Kennung.", [ACCOUNT],
          [f("kennung", "Standortkennung", required=True, change="fixed", unique=True),
           f("name", "Name", required=True), f("adresse", "Adresse", change="by_article")]),
        a("gebaeude", "Gebäude", "Ein Gebäude an einem Standort.", ["standort"],
          [f("name", "Name", required=True)]),
        a("etage", "Etage", "Eine Etage in einem Gebäude.", ["gebaeude"],
          [f("name", "Name", required=True)]),
        a("raum", "Raum", "Ein Raum auf einer Etage.", ["etage"],
          [f("nummer", "Raumnummer", required=True), f("name", "Bezeichnung")]),
        a("arbeitsplatz", "Arbeitsplatz", "Ein Arbeitsplatz in einem Raum.", ["raum"],
          [f("bezeichnung", "Bezeichnung", required=True)]),
        a("ansprechpartner", "Ansprechpartner",
          "Eine Person des Kunden: bekommt eine Anmeldung und ist für den Knoten zuständig, "
          "unter dem sie bestellt wird.", [ACCOUNT, "standort"],
          [f("name", "Name", required=True), f("email", "E-Mail", "email", required=True,
                                                 change="fixed"), dict(ROLE_FIELD)],
          contact=True),
        # Stufe 2 (RFC-0123 §11): eine Leistung, die als Bündel an einen Vorgang geht
        a("einrichtung", "Arbeitsplatz einrichten",
          "Ein Techniker richtet den Arbeitsplatz ein (Rechner, Bildschirm, Netz). "
          "Der Dienstleister schickt erst ein Angebot.", ["arbeitsplatz"],
          [f("wunschtermin", "Wunschtermin", "date"), f("hinweis", "Hinweis für den Techniker")],
          **{"class": "B", "quote_required": True, "queue": "service"}),
    ]
