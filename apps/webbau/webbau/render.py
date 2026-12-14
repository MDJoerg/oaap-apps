"""Aus dem Modell wird HTML (I-84): ein Renderer für Vorschau und Veröffentlichung.

`render_page(site, page, ctx)` schreibt eine ganze Seite. Mit `ctx.edit` trägt
sie Markierungen für den Editor (`data-wb-*`, Platzhalter, Knöpfe); ohne ist sie
fertiges, statisches HTML ohne ein einziges Skript: Canonical, Beschreibung,
Open Graph, strukturierte Daten (Organisation, Veranstaltungen), Bilder mit
Maßen, srcset und lazy, Impressum und Datenschutz in jeder Fußzeile.
"""
import datetime
import html
import json
from urllib.parse import quote

from . import feeds, model

esc = html.escape
MONTHS_LONG = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
               "November", "Dezember"]
MONTHS = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]
WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


class Ctx:
    """edit: Vorschau im Editor. base: Wurzel der Seitenadressen ("/" oder
    "/edit/preview/"). media: Wurzel der Bilder. site_url: öffentliche Adresse
    ohne Schrägstrich am Ende (für Canonical), "" wenn unbekannt."""

    def __init__(self, edit=False, base="/", media="/img/", site_url="", today=None, assets="",
                 cases=None):
        self.edit, self.base, self.media, self.site_url = edit, base, media, site_url.rstrip("/")
        self.today = today or datetime.date.today()
        self.assets = assets
        self.h1_done = False
        self.slug = ""
        # Für das Formular im Editor: {"ok": bool, "queues": {id: Titel}, "default": id,
        # "waiting": n} -- was die App über die Vorgänge weiß; None = unbekannt.
        self.cases = cases
        self.has_privacy = False
        # 0.7.0: {Baustein-ID: Anzahl} der Stimmen, die auf Freigabe warten (nur im Editor).
        self.voices = {}
        # 0.10.0: eine Fassung für eine Test-Ausgabe (RFC-0151 §7) -- ein Band oben.
        self.test = False


def page_href(ctx, slug):
    return ctx.base + (slug + "/" if slug else "")


def link_href(ctx, link):
    """Eigene Seiten (/slug/) folgen in der Vorschau der Vorschau."""
    if ctx.edit and link.startswith("/") and not link.startswith("//"):
        return ctx.base + link.lstrip("/")
    return link


# ------------------------------------------------------------ Feldbausteine
def field(ctx, tag, value, path, ph, cls="", line=True):
    """Ein Textfeld. Leer und veröffentlicht → nichts."""
    if not value and not ctx.edit:
        return ""
    c = f' class="{cls}"' if cls else ""
    if ctx.edit:
        kind = "line" if line else "text"
        return (f'<{tag}{c} data-wb-f="{esc(path)}" data-wb-kind="{kind}" data-wb-ph="{esc(ph)}">'
                f'{esc(value or "")}</{tag}>')
    if line:
        return f"<{tag}{c}>{esc(value)}</{tag}>"
    paras = [p for p in value.split("\n\n") if p.strip()]
    inner = "".join("<p>" + esc(p).replace("\n", "<br>") + "</p>" for p in paras)
    return f'<div{c}>{inner}</div>'


def heading(ctx, value, path, ph, cls=""):
    if ctx.h1_done:
        return field(ctx, "h2", value, path, ph, cls)
    if value or ctx.edit:
        ctx.h1_done = True
    return field(ctx, "h1", value, path, ph, cls)


def image(ctx, img, path, sizes, cls="", eager=False, ph="Bild wählen"):
    if not img:
        if not ctx.edit:
            return ""
        return (f'<div class="wb-img-ph {cls}" data-wb-img="{esc(path)}">'
                f'<span>{esc(ph)}</span></div>')
    src = ctx.media + img["src"]
    small = ctx.media + img["src_small"]
    srcset = f' srcset="{esc(small)} 800w, {esc(src)} {img["w"]}w" sizes="{esc(sizes)}"' \
        if img["src_small"] != img["src"] else ""
    load = ' fetchpriority="high"' if eager else ' loading="lazy" decoding="async"'
    data = f' data-wb-img="{esc(path)}" data-wb-alt="{esc(img.get("alt") or "")}"' if ctx.edit else ""
    return (f'<img class="{cls}" src="{esc(src)}"{srcset} width="{img["w"]}" height="{img["h"]}" '
            f'alt="{esc(img.get("alt") or "")}"{load}{data}>')


def button(ctx, b, cls="wb-btn"):
    text, link = b.get("button_text") or "", b.get("button_link") or ""
    if not ctx.edit:
        if not text or not link:
            return ""
        return f'<a class="{cls}" href="{esc(link_href(ctx, link))}">{esc(text)}</a>'
    return (f'<span class="{cls}" data-wb-link="button_link" data-wb-href="{esc(link)}">'
            f'<span data-wb-f="button_text" data-wb-kind="line" data-wb-ph="Knopftext">{esc(text)}</span>'
            f'</span>')


# ----------------------------------------------------------------- Bausteine
def b_hero(ctx, b, first):
    v = model.variant(b)
    img = b.get("image")
    if v == "split":
        if img or ctx.edit:
            pic = image(ctx, img, "image", "(max-width: 760px) 100vw, 50vw", "wb-hs-pic", eager=first,
                        ph="Bild wählen")
        else:
            pic = '<div class="wb-hs-deco" aria-hidden="true"></div>'
        return ('<div class="wb-hero wb-hero-split"><div class="wb-wrap wb-hs"><div class="wb-hs-text">'
                + heading(ctx, b.get("title"), "title", "Großer Titel")
                + field(ctx, "div", b.get("text"), "text", "Ein, zwei Sätze, worum es geht", "wb-lead", False)
                + button(ctx, b, "wb-btn") + '</div><div class="wb-hs-img">' + pic + "</div></div></div>")
    bg = ""
    if img:
        bg = image(ctx, img, "image", "100vw", "wb-hero-bg", eager=first)
    if ctx.edit:   # das Bild liegt unter dem Verlauf; der Knopf führt zu ihm
        bg += ('<button type="button" class="wb-edit-chip wb-hero-pick" '
               + ('data-wb-img-proxy>Hintergrundbild' if img else 'data-wb-img="image">Hintergrundbild wählen')
               + '</button>')
    return (f'<div class="wb-hero wb-hero-{v}{" wb-hero-img" if img else ""}">{bg}<div class="wb-wrap wb-hero-in">'
            + heading(ctx, b.get("title"), "title", "Großer Titel")
            + field(ctx, "div", b.get("text"), "text", "Ein, zwei Sätze, worum es geht", "wb-lead", False)
            + button(ctx, b, "wb-btn wb-btn-accent")
            + "</div></div>")


def b_text_image(ctx, b, first):
    if not ctx.edit and not b.get("image"):
        return b_text(ctx, b, first)
    side = b.get("image_side") or "right"
    flip = ""
    if ctx.edit:
        other = "left" if side == "right" else "right"
        flip = (f'<button type="button" class="wb-edit-chip" data-wb-choice="image_side" '
                f'data-wb-value="{other}">Bild {"links" if other == "left" else "rechts"}</button>')
    return (f'<div class="wb-wrap wb-ti wb-ti-{side}"><div class="wb-ti-text">'
            + heading(ctx, b.get("title"), "title", "Überschrift")
            + field(ctx, "div", b.get("text"), "text", "Erzählen Sie hier mehr …", "wb-prose", False)
            + flip + '</div><div class="wb-ti-img">'
            + image(ctx, b.get("image"), "image", "(max-width: 760px) 100vw, 50vw", "wb-rounded", eager=first)
            + "</div></div>")


def b_text(ctx, b, first):
    return ('<div class="wb-wrap wb-narrow">'
            + heading(ctx, b.get("title"), "title", "Überschrift")
            + field(ctx, "div", b.get("text"), "text", "Text …", "wb-prose", False) + "</div>")


def b_cta(ctx, b, first):
    return (f'<div class="wb-cta wb-cta-{model.variant(b)}"><div class="wb-wrap wb-narrow wb-center">'
            + heading(ctx, b.get("title"), "title", "Machen Sie mit!")
            + field(ctx, "div", b.get("text"), "text", "Ein Satz, warum es sich lohnt", "wb-lead", False)
            + button(ctx, b, "wb-btn wb-btn-light" if model.variant(b) == "color" else "wb-btn")
            + "</div></div>")


def items_tools(ctx, i, n):
    if not ctx.edit:
        return ""
    return (f'<span class="wb-item-tools">'
            f'<button type="button" data-wb-item-move="{i}" data-wb-by="-1" title="Nach vorn"'
            f'{" disabled" if i == 0 else ""}>‹</button>'
            f'<button type="button" data-wb-item-move="{i}" data-wb-by="1" title="Nach hinten"'
            f'{" disabled" if i == n - 1 else ""}>›</button>'
            f'<button type="button" data-wb-item-del="{i}" title="Eintrag entfernen">✕</button></span>')


def add_item(ctx, label):
    return (f'<button type="button" class="wb-edit-add" data-wb-item-add>+ {esc(label)}</button>'
            if ctx.edit else "")


def fmt_date(iso):
    try:
        d = datetime.date.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return d


def b_events(ctx, b, first):
    items = b.get("items") or []
    shown = []
    for i, it in enumerate(items):
        d = fmt_date(it.get("date"))
        if not ctx.edit:
            if not it.get("title") or (d and d < ctx.today):
                continue          # Vergangenes fällt bei jedem Veröffentlichen heraus
        shown.append((i, it, d))
    if not ctx.edit:
        shown.sort(key=lambda x: (x[2] or datetime.date.max, x[1].get("time") or ""))
    rows = []
    for i, it, d in shown:
        p = f"items.{i}."
        if ctx.edit:
            badge = (f'<span class="wb-ev-date"><input type="date" data-wb-date="{p}date" '
                     f'value="{esc(it.get("date") or "")}" aria-label="Datum"></span>')
        elif d:
            badge = (f'<time class="wb-ev-date" datetime="{d.isoformat()}"><b>{d.day}</b>'
                     f'<span>{MONTHS[d.month - 1]}</span><small>{WEEKDAYS[d.weekday()]}</small></time>')
        else:
            badge = '<span class="wb-ev-date"><b>?</b></span>'
        rows.append(f'<li class="wb-ev">{badge}<div>'
                    + field(ctx, "strong", it.get("title"), p + "title", "Was?")
                    + '<div class="wb-ev-meta">'
                    + field(ctx, "span", it.get("time"), p + "time", "Uhrzeit")
                    + field(ctx, "span", it.get("place"), p + "place", "Wo?")
                    + "</div></div>" + items_tools(ctx, i, len(items)) + "</li>")
    empty = "" if rows or ctx.edit else '<p class="wb-muted">Zurzeit keine Termine.</p>'
    sub = ""
    if rows and not ctx.edit:      # 0.9.0: alle Termine der Seite im eigenen Kalender
        host = ctx.site_url.split("://", 1)[-1] if ctx.site_url else ""
        href = f"webcal://{host}/termine.ics" if host else "/termine.ics"
        sub = f'<p class="wb-ev-sub"><a href="{esc(href)}">Termine im Kalender abonnieren</a></p>'
    return ('<div class="wb-wrap">' + heading(ctx, b.get("title"), "title", "Termine")
            + f'<ul class="wb-events">{"".join(rows)}</ul>{empty}{sub}' + add_item(ctx, "Termin") + "</div>")


def b_cards(ctx, b, first):
    items = b.get("items") or []
    cards = []
    for i, it in enumerate(items):
        if not ctx.edit and not it.get("name"):
            continue
        p = f"items.{i}."
        cards.append('<li class="wb-card">'
                     + image(ctx, it.get("image"), p + "image", "(max-width: 760px) 50vw, 240px", "wb-card-img",
                             ph="Foto")
                     + field(ctx, "strong", it.get("name"), p + "name", "Name")
                     + field(ctx, "span", it.get("role"), p + "role", "Aufgabe", "wb-muted")
                     + items_tools(ctx, i, len(items)) + "</li>")
    return ('<div class="wb-wrap">' + heading(ctx, b.get("title"), "title", "Unser Team")
            + f'<ul class="wb-cards wb-cards-{model.variant(b)}">{"".join(cards)}</ul>' + add_item(ctx, "Person") + "</div>")


def b_sponsors(ctx, b, first):
    items = b.get("items") or []
    logos = []
    for i, it in enumerate(items):
        if not ctx.edit and not (it.get("name") or it.get("image")):
            continue
        p = f"items.{i}."
        img = image(ctx, it.get("image"), p + "image", "200px", "wb-sp-img", ph="Logo")
        name = field(ctx, "span", it.get("name"), p + "name", "Name", "wb-sp-name")
        if ctx.edit:
            inner = (img + name + f'<span class="wb-edit-chip" data-wb-link="{p}link" '
                     f'data-wb-href="{esc(it.get("link") or "")}">Link</span>')
        elif it.get("image"):
            # Mit Logo trägt das Bild den Namen (alt), sonst stünde er zweimal da.
            inner = img if it["image"].get("alt") else image(
                ctx, dict(it["image"], alt=it.get("name") or ""), p + "image", "200px", "wb-sp-img")
        else:
            inner = name
        if not ctx.edit and it.get("link"):
            inner = f'<a href="{esc(it["link"])}" rel="sponsored noopener">{inner}</a>'
        logos.append(f'<li class="wb-sp">{inner}{items_tools(ctx, i, len(items))}</li>')
    return ('<div class="wb-wrap">' + heading(ctx, b.get("title"), "title", "Unsere Sponsoren")
            + f'<ul class="wb-sponsors">{"".join(logos)}</ul>' + add_item(ctx, "Sponsor") + "</div>")


def b_contact(ctx, b, first):
    email, phone = b.get("email") or "", b.get("phone") or ""
    if ctx.edit:
        mail = field(ctx, "span", email, "email", "E-Mail")
        tel = field(ctx, "span", phone, "phone", "Telefon")
    else:
        mail = f'<a href="mailto:{esc(email)}">{esc(email)}</a>' if email else ""
        tel = f'<a href="tel:{esc(quote(phone.replace(" ", ""), safe="+"))}">{esc(phone)}</a>' if phone else ""
    rows = []
    for label, v in (("Adresse", field(ctx, "div", b.get("address"), "address", "Straße\nPLZ Ort",
                                       "wb-addr", False)),
                     ("E-Mail", mail), ("Telefon", tel),
                     ("Zeiten", field(ctx, "div", b.get("hours"), "hours", "z. B. Di + Do 18–20 Uhr", "", False))):
        if v:
            rows.append(f"<div><dt>{label}</dt><dd>{v}</dd></div>")
    return ('<div class="wb-wrap wb-contact">' + '<div>' + heading(ctx, b.get("title"), "title", "Kontakt")
            + field(ctx, "div", b.get("text"), "text", "Wir freuen uns auf Ihre Nachricht.", "wb-prose", False)
            + f'</div><dl class="wb-dl">{"".join(rows)}</dl></div>')


def queue_chip(ctx, b, label):
    """Im Editor: in welchen Eingang der Vorgänge etwas geht (Formular, Stimmen)."""
    c = ctx.cases
    queues = (c or {}).get("queues") or {}
    cur = b.get("queue") or ""
    if c and c.get("ok"):
        opts = [("", "Standard-Eingang" + (f" ({queues.get(c.get('default'), c.get('default'))})"
                                            if c.get("default") else ""))]
        opts += sorted(queues.items(), key=lambda x: x[1].lower())
        if cur and cur not in queues:
            opts.append((cur, f"{cur} (gibt es nicht mehr)"))
        sel = "".join(f'<option value="{esc(k)}"{" selected" if k == cur else ""}>{esc(v)}</option>'
                      for k, v in opts)
        where = (f'<label class="wb-edit-chip wb-form-queue">{esc(label)}'
                 f'<select data-wb-queue="queue">{sel}</select></label>')
    else:
        why = (c or {}).get("why") or "Die Vorgänge sind gerade nicht erreichbar."
        where = (f'<p class="wb-edit-warn">{esc(why)} Was ankommt, bleibt in der App liegen und wird '
                 f'nachgereicht, sobald es geht.</p>')
    if c and c.get("waiting"):
        where += f'<p class="wb-edit-warn">{c["waiting"]} Meldung(en) warten auf Weitergabe an die Vorgänge.</p>'
    return where


FORM_ACTION = "/_form/send"
FORM_LIMITS = {"name": 120, "email": 200, "phone": 60, "message": 5000}


def b_form(ctx, b, first):
    """Veröffentlicht ein echtes Formular ohne Skript (Ziel /_form/send, das die App
    zum Vorgang macht); im Editor dieselbe Gestalt ohne Formular, dazu der Eingang."""
    btn_text = b.get("button_text") or ""
    privacy = (' <a href="' + esc(page_href(ctx, "datenschutz")) + '">Datenschutz</a>') if ctx.has_privacy else ""
    consent = ("Ich bin einverstanden, dass meine Angaben zur Bearbeitung meiner Anfrage gespeichert "
               "werden." + privacy)
    head = (heading(ctx, b.get("title"), "title", "Schreiben Sie uns")
            + field(ctx, "div", b.get("text"), "text", "Wir antworten in der Regel innerhalb weniger Tage.",
                    "wb-prose", False))
    if ctx.edit:
        def box(label, tag="input"):
            inner = '<span class="wb-fake wb-fake-area"></span>' if tag == "textarea" else '<span class="wb-fake"></span>'
            return f'<div class="wb-fl"><span>{label}</span>{inner}</div>'
        where = queue_chip(ctx, b, "Nachrichten gehen als Vorgang in: ")
        form = ('<div class="wb-form">' + box("Name") + box("E-Mail") + box("Telefon (freiwillig)")
                + box("Nachricht", "textarea")
                + f'<p class="wb-consent"><span class="wb-fake wb-fake-box"></span> <span>{consent}</span></p>'
                + '<span class="wb-btn">' + field(ctx, "span", btn_text, "button_text", "Nachricht senden")
                + '</span></div>'
                + '<div class="wb-edit-thanks"><span>Nach dem Senden steht da:</span>'
                + field(ctx, "div", b.get("thanks"), "thanks", "Danke! Wir melden uns bald.", "", False)
                + '</div>' + where)
    else:
        L = FORM_LIMITS
        form = (f'<form class="wb-form" method="post" action="{FORM_ACTION}">'
                f'<input type="hidden" name="p" value="{esc(ctx.slug)}">'
                f'<input type="hidden" name="b" value="{esc(b["id"])}">'
                # Köder: Menschen sehen das Feld nicht, Programme füllen es aus.
                '<div class="wb-hp" aria-hidden="true"><label>Bitte leer lassen '
                '<input name="website" tabindex="-1" autocomplete="off"></label></div>'
                f'<label class="wb-fl"><span>Name</span><input name="name" required maxlength="{L["name"]}" '
                'autocomplete="name"></label>'
                f'<label class="wb-fl"><span>E-Mail</span><input type="email" name="email" required '
                f'maxlength="{L["email"]}" autocomplete="email"></label>'
                f'<label class="wb-fl"><span>Telefon (freiwillig)</span><input type="tel" name="phone" '
                f'maxlength="{L["phone"]}" autocomplete="tel"></label>'
                f'<label class="wb-fl"><span>Nachricht</span><textarea name="message" required rows="6" '
                f'maxlength="{L["message"]}"></textarea></label>'
                f'<label class="wb-consent"><input type="checkbox" name="consent" value="1" required> '
                f'<span>{consent}</span></label>'
                f'<button class="wb-btn" type="submit">{esc(btn_text or "Nachricht senden")}</button></form>')
    return '<div class="wb-wrap wb-narrow">' + head + form + "</div>"


# ------------------------------------------- Prozessformular (0.11.0, RFC-0152 Stufe 3)
PROCESS_ACTION = "/_form/prozess"
PROCESS_TEXT_AREA = 200       # längere Textfelder als mehrzeiliges Feld


def live_form(ctx, b):
    """Im Editor: das Startformular, wie die Vorgänge es JETZT anbieten (oder None)."""
    for x in ((ctx.cases or {}).get("forms") or []):
        if x.get("key") == b.get("process"):
            return x
    return None


def process_input(f):
    """Ein Feld des Startformulars als Eingabe ohne Skript. Name f_<feld>."""
    n = "f_" + f["name"]
    req = " required" if f.get("required") else ""
    t = f.get("type")
    choices = f.get("choices") if t in ("choice", "unit") else None
    if t == "yesno":
        ctl = (f'<select name="{esc(n)}"{req}><option value="">—</option><option value="ja">Ja</option>'
               '<option value="nein">Nein</option></select>')
    elif choices:
        ctl = (f'<select name="{esc(n)}"{req}><option value="">—</option>'
               + "".join(f'<option value="{esc(c)}">{esc(c)}</option>' for c in choices) + "</select>")
    elif t == "number":
        ctl = f'<input type="number" step="any" name="{esc(n)}"{req}>'
    elif t == "date":
        ctl = f'<input type="date" name="{esc(n)}"{req}>'
    else:
        mx = int(f.get("max") or 200)
        ctl = (f'<textarea name="{esc(n)}" rows="5" maxlength="{mx}"{req}></textarea>' if mx > PROCESS_TEXT_AREA
               else f'<input name="{esc(n)}" maxlength="{mx}"{req}>')
    label = esc(f.get("label") or f["name"]) + ("" if f.get("required") else " (freiwillig)")
    hint = f'<small class="wb-help">{esc(f["description"])}</small>' if f.get("description") else ""
    return f'<label class="wb-fl"><span>{label}</span>{ctl}{hint}</label>'


def process_chip(ctx, b):
    """Im Editor: welcher Prozess (die öffentlichen Startformulare der Vorgänge)."""
    c = ctx.cases or {}
    if not c.get("ok"):
        return ""
    cur = b.get("process") or ""
    opts = [("", "– Prozess wählen –")] + [(x["key"], f'{x.get("name") or x["key"]} (V{x.get("version")})')
                                           for x in c.get("forms") or []]
    if cur and cur not in {k for k, _ in opts}:
        opts.append((cur, f"{cur} (kein öffentliches Startformular)"))
    sel = "".join(f'<option value="{esc(k)}"{" selected" if k == cur else ""}>{esc(v)}</option>' for k, v in opts)
    return (f'<label class="wb-edit-chip wb-form-queue">Startet den Prozess: '
            f'<select data-wb-select="process">{sel}</select></label>')


def b_process(ctx, b, first):
    """Das Startformular eines Prozesses (§8): veröffentlicht ein Formular ohne Skript aus
    der eingefrorenen Feldliste (`form`); im Editor die Wahl des Prozesses und die Felder,
    wie sie die Vorgänge jetzt anbieten."""
    btn_text = b.get("button_text") or ""
    privacy = (' <a href="' + esc(page_href(ctx, "datenschutz")) + '">Datenschutz</a>') if ctx.has_privacy else ""
    consent = ("Ich bin einverstanden, dass meine Angaben zur Bearbeitung meiner Anfrage gespeichert "
               "werden." + privacy)
    head = (heading(ctx, b.get("title"), "title", "Ihre Anfrage")
            + field(ctx, "div", b.get("text"), "text", "Ein Satz, wozu das Formular dient (darf leer bleiben)",
                    "wb-prose", False))
    if ctx.edit:
        spec = live_form(ctx, b) or b.get("form")
        if spec:
            boxes = "".join(
                f'<div class="wb-fl"><span>{esc(f.get("label") or f["name"])}'
                f'{"" if f.get("required") else " (freiwillig)"}</span><span class="wb-fake"></span></div>'
                for f in spec.get("fields") or [])
        else:
            boxes = ('<p class="wb-edit-warn">Noch kein Prozess gewählt – die Felder kommen aus dem Prozess '
                     '(App „Vorgänge“, Reiter „Prozesse“, ein Start mit Formular für Webseiten).</p>')
        form = ('<div class="wb-form">' + boxes
                + f'<p class="wb-consent"><span class="wb-fake wb-fake-box"></span> <span>{consent}</span></p>'
                + '<span class="wb-btn">' + field(ctx, "span", btn_text, "button_text", "Absenden")
                + '</span></div>'
                + '<div class="wb-edit-thanks"><span>Nach dem Senden steht da:</span>'
                + field(ctx, "div", b.get("thanks"), "thanks", "Danke! Ihre Anfrage ist angekommen.", "", False)
                + '</div>' + process_chip(ctx, b) + queue_chip(ctx, b, "Der Vorgang beginnt im Eingang: "))
    else:
        spec = b.get("form") or {}
        form = (f'<form class="wb-form" method="post" action="{PROCESS_ACTION}">'
                f'<input type="hidden" name="p" value="{esc(ctx.slug)}">'
                f'<input type="hidden" name="b" value="{esc(b["id"])}">'
                '<div class="wb-hp" aria-hidden="true"><label>Bitte leer lassen '
                '<input name="website" tabindex="-1" autocomplete="off"></label></div>'
                + "".join(process_input(f) for f in spec.get("fields") or [])
                + f'<label class="wb-consent"><input type="checkbox" name="consent" value="1" required> '
                f'<span>{consent}</span></label>'
                f'<button class="wb-btn" type="submit">{esc(btn_text or "Absenden")}</button></form>')
    return '<div class="wb-wrap wb-narrow">' + head + form + "</div>"


def items_of(ctx, b, need):
    """(Index, Eintrag) der Einträge, die erscheinen: im Editor alle, sonst die mit
    einem der Felder `need`."""
    return [(i, it) for i, it in enumerate(b.get("items") or [])
            if ctx.edit or any(it.get(k) for k in need)]


def block_head(ctx, b, ph, lead=True):
    out = heading(ctx, b.get("title"), "title", ph)
    if lead and "text" in model.BLOCKS[b["type"]]["fields"]:
        out += field(ctx, "div", b.get("text"), "text", "Ein Satz zur Einleitung (darf leer bleiben)",
                     "wb-intro", False)
    return out


def b_features(ctx, b, first):
    items = b.get("items") or []
    rows = []
    for i, it in items_of(ctx, b, ("title", "text")):
        p = f"items.{i}."
        rows.append('<li class="wb-feat">'
                    + field(ctx, "span", it.get("icon"), p + "icon", "★", "wb-feat-ic")
                    + '<div>' + field(ctx, "h3", it.get("title"), p + "title", "Was bieten Sie?")
                    + field(ctx, "div", it.get("text"), p + "text", "Ein, zwei Sätze dazu", "wb-feat-tx", False)
                    + "</div>" + items_tools(ctx, i, len(items)) + "</li>")
    return ('<div class="wb-wrap">' + block_head(ctx, b, "Das bieten wir")
            + f'<ul class="wb-feats wb-feats-{model.variant(b)}">{"".join(rows)}</ul>'
            + add_item(ctx, "Angebot") + "</div>")


def b_gallery(ctx, b, first):
    items = b.get("items") or []
    figs = []
    for i, it in items_of(ctx, b, ("image",)):
        p = f"items.{i}."
        pic = image(ctx, it.get("image"), p + "image", "(max-width: 760px) 50vw, 33vw", "wb-gal-img", ph="Foto")
        if not ctx.edit:
            pic = f'<a href="{esc(ctx.media + it["image"]["src"])}">{pic}</a>'
        figs.append('<li><figure>' + pic + field(ctx, "figcaption", it.get("caption"), p + "caption", "Bildunterschrift")
                    + "</figure>" + items_tools(ctx, i, len(items)) + "</li>")
    return ('<div class="wb-wrap">' + block_head(ctx, b, "Eindrücke")
            + f'<ul class="wb-gal wb-gal-{model.variant(b)}">{"".join(figs)}</ul>' + add_item(ctx, "Foto") + "</div>")


def b_faq(ctx, b, first):
    items = b.get("items") or []
    rows = []
    for i, it in items_of(ctx, b, ("question",)):
        p = f"items.{i}."
        q = field(ctx, "span", it.get("question"), p + "question", "Frage")
        a = field(ctx, "div", it.get("answer"), p + "answer", "Antwort", "wb-faq-a", False)
        if ctx.edit:
            rows.append(f'<div class="wb-faq-i wb-faq-ed"><div class="wb-faq-q">{q}</div>{a}'
                        + items_tools(ctx, i, len(items)) + "</div>")
        else:
            rows.append(f'<details class="wb-faq-i"><summary class="wb-faq-q">{q}</summary>{a}</details>')
    return ('<div class="wb-wrap wb-narrow">' + block_head(ctx, b, "Häufige Fragen")
            + f'<div class="wb-faq">{"".join(rows)}</div>' + add_item(ctx, "Frage") + "</div>")


def b_pricing(ctx, b, first):
    items = b.get("items") or []
    v = model.variant(b)
    rows = []
    for i, it in items_of(ctx, b, ("name", "price")):
        p = f"items.{i}."
        feats = it.get("features") or ""
        if ctx.edit:
            fl = field(ctx, "div", feats, p + "features", "Was dazugehört, eine Zeile je Punkt", "wb-pr-f", False)
        elif v == "list":
            fl = f'<div class="wb-pr-f">{esc(feats)}</div>' if feats else ""
        else:
            lines = [x.strip() for x in feats.split("\n") if x.strip()]
            fl = ('<ul class="wb-pr-f">' + "".join(f"<li>{esc(x)}</li>" for x in lines) + "</ul>") if lines else ""
        rows.append('<li class="wb-pr">' + '<div class="wb-pr-head">'
                    + field(ctx, "h3", it.get("name"), p + "name", "Name")
                    + '<span class="wb-pr-dots" aria-hidden="true"></span>'
                    + field(ctx, "strong", it.get("price"), p + "price", "Preis", "wb-pr-price")
                    + "</div>" + field(ctx, "span", it.get("note"), p + "note", "z. B. pro Monat", "wb-muted wb-pr-note")
                    + fl + items_tools(ctx, i, len(items)) + "</li>")
    return ('<div class="wb-wrap">' + block_head(ctx, b, "Preise")
            + f'<ul class="wb-prices wb-prices-{v}">{"".join(rows)}</ul>' + add_item(ctx, "Eintrag") + "</div>")


def b_hours(ctx, b, first):
    items = b.get("items") or []
    rows = []
    for i, it in items_of(ctx, b, ("days", "time")):
        p = f"items.{i}."
        rows.append('<div class="wb-hr">' + field(ctx, "dt", it.get("days"), p + "days", "Montag–Freitag")
                    + field(ctx, "dd", it.get("time"), p + "time", "9–18 Uhr")
                    + items_tools(ctx, i, len(items)) + "</div>")
    return ('<div class="wb-wrap wb-narrow">' + block_head(ctx, b, "Öffnungszeiten")
            + f'<dl class="wb-hours">{"".join(rows)}</dl>' + add_item(ctx, "Zeile")
            + field(ctx, "div", b.get("note"), "note", "Hinweis, z. B. an Feiertagen geschlossen", "wb-muted wb-hr-note",
                    False) + "</div>")


def b_stats(ctx, b, first):
    items = b.get("items") or []
    rows = []
    for i, it in items_of(ctx, b, ("value",)):
        p = f"items.{i}."
        rows.append('<li>' + field(ctx, "strong", it.get("value"), p + "value", "100")
                    + field(ctx, "span", it.get("label"), p + "label", "wofür die Zahl steht")
                    + items_tools(ctx, i, len(items)) + "</li>")
    return (f'<div class="wb-stats-box wb-stats-{model.variant(b)}"><div class="wb-wrap">'
            + block_head(ctx, b, "Überschrift (darf leer bleiben)")
            + f'<ul class="wb-stats">{"".join(rows)}</ul>' + add_item(ctx, "Zahl") + "</div></div>")


VOICE_ACTION = "/_form/voice"
VOICE_LIMITS = {"name": 120, "role": 80, "text": 1000}
STAR_WORDS = {"5": "sehr gut", "4": "gut", "3": "in Ordnung", "2": "geht so", "1": "schlecht"}


def stars(n):
    """Sterne als Text, lesbar auch ohne Bild und für Vorleseprogramme."""
    n = int(n or 0)
    if not n:
        return ""
    return (f'<p class="wb-stars" role="img" aria-label="{n} von 5 Sternen">{"★" * n}'
            f'<span aria-hidden="true">{"★" * (5 - n)}</span></p>')


def stars_select(ctx, path, cur):
    opts = [("", "ohne Sterne")] + [(k, "★" * int(k) + " " + STAR_WORDS[k]) for k in ("5", "4", "3", "2", "1")]
    return (f'<select class="wb-stars-sel" data-wb-select="{esc(path)}" aria-label="Sterne">'
            + "".join(f'<option value="{k}"{" selected" if k == (cur or "") else ""}>{esc(v)}</option>'
                      for k, v in opts) + "</select>")


def voice_form(ctx, b):
    """Besucher schreiben selbst eine Stimme: ohne Skript, zum Aufklappen. Sie wird ein
    Vorgang und erscheint erst nach der Freigabe."""
    privacy = (' <a href="' + esc(page_href(ctx, "datenschutz")) + '">Datenschutz</a>') if ctx.has_privacy else ""
    consent = ("Ich bin einverstanden, dass mein Text mit Namen auf dieser Seite erscheint, wenn er "
               "freigegeben wird." + privacy)
    if ctx.edit:
        n = ctx.voices.get(b["id"], 0)
        waiting = (f'<p class="wb-edit-warn">{n} Stimme{"n" if n != 1 else ""} warte{"n" if n != 1 else "t"} auf '
                   f'Ihre Freigabe – im Reiter „Stimmen“.</p>' if n else "")
        on = bool(b.get("collect"))
        chip = (f'<label class="wb-edit-chip"><input type="checkbox" data-wb-flag="collect"{" checked" if on else ""}>'
                ' Besucher dürfen eine eigene Stimme abgeben</label>')
        if not on:
            return f'<div class="wb-voice-edit">{chip}</div>'
        return ('<div class="wb-voice-edit"><span class="wb-btn wb-btn-ghost">Eigene Stimme abgeben</span>' + chip
                + queue_chip(ctx, b, "Neue Stimmen gehen als Vorgang in: ")
                + '<p class="wb-muted">Neue Stimmen erscheinen erst, wenn Sie sie im Reiter „Stimmen“ '
                  'freigeben.</p>' + waiting + "</div>")
    if not b.get("collect"):
        return ""
    L = VOICE_LIMITS
    opts = '<option value="">keine Angabe</option>' + "".join(
        f'<option value="{k}">{"★" * int(k)} {STAR_WORDS[k]}</option>' for k in ("5", "4", "3", "2", "1"))
    return ('<details class="wb-voice"><summary class="wb-btn wb-btn-ghost">Eigene Stimme abgeben</summary>'
            f'<form class="wb-form" method="post" action="{VOICE_ACTION}">'
            f'<input type="hidden" name="p" value="{esc(ctx.slug)}">'
            f'<input type="hidden" name="b" value="{esc(b["id"])}">'
            '<div class="wb-hp" aria-hidden="true"><label>Bitte leer lassen '
            '<input name="website" tabindex="-1" autocomplete="off"></label></div>'
            f'<label class="wb-fl"><span>Ihr Name</span><input name="name" required maxlength="{L["name"]}" '
            'autocomplete="name"></label>'
            f'<label class="wb-fl"><span>Wer Sie sind (freiwillig, z. B. Mitglied, Gast)</span>'
            f'<input name="role" maxlength="{L["role"]}"></label>'
            f'<label class="wb-fl"><span>Sterne (freiwillig)</span><select name="stars">{opts}</select></label>'
            f'<label class="wb-fl"><span>Ihre Stimme</span><textarea name="text" required rows="4" '
            f'maxlength="{L["text"]}"></textarea></label>'
            f'<label class="wb-consent"><input type="checkbox" name="consent" value="1" required> '
            f'<span>{consent}</span></label>'
            '<button class="wb-btn" type="submit">Absenden</button></form></details>')


def b_quotes(ctx, b, first):
    items = b.get("items") or []
    rows = []
    for i, it in items_of(ctx, b, ("text",)):
        p = f"items.{i}."
        st = stars_select(ctx, p + "stars", it.get("stars")) if ctx.edit else stars(it.get("stars"))
        rows.append('<li><figure class="wb-q">' + st + '<blockquote>'
                    + field(ctx, "div", it.get("text"), p + "text", "Was hat die Person gesagt?", "", False)
                    + "</blockquote><figcaption>" + field(ctx, "strong", it.get("name"), p + "name", "Name")
                    + field(ctx, "span", it.get("role"), p + "role", "z. B. Mitglied seit 2015", "wb-muted")
                    + "</figcaption></figure>" + items_tools(ctx, i, len(items)) + "</li>")
    ul = f'<ul class="wb-quotes wb-quotes-{model.variant(b)}">{"".join(rows)}</ul>' if rows else ""
    return ('<div class="wb-wrap">' + block_head(ctx, b, "Das sagen andere") + ul
            + add_item(ctx, "Stimme") + voice_form(ctx, b) + "</div>")


def long_date(d):
    return f"{d.day}. {MONTHS_LONG[d.month - 1]} {d.year}"


def b_news(ctx, b, first):
    items = b.get("items") or []
    shown = [(i, it, fmt_date(it.get("date"))) for i, it in items_of(ctx, b, ("title",))]
    if not ctx.edit:      # Neuestes zuerst
        shown.sort(key=lambda x: x[2] or datetime.date.min, reverse=True)
    rows = []
    for i, it, d in shown:
        p = f"items.{i}."
        if ctx.edit:
            when = (f'<input type="date" class="wb-news-date" data-wb-date="{p}date" '
                    f'value="{esc(it.get("date") or "")}" aria-label="Datum">')
        else:
            when = f'<time datetime="{d.isoformat()}">{long_date(d)}</time>' if d else ""
        rows.append('<li><article class="wb-news-i">' + when
                    + field(ctx, "h3", it.get("title"), p + "title", "Überschrift der Meldung")
                    + field(ctx, "div", it.get("text"), p + "text", "Was gibt es Neues?", "wb-prose", False)
                    + "</article>" + items_tools(ctx, i, len(items)) + "</li>")
    return ('<div class="wb-wrap">' + block_head(ctx, b, "Neuigkeiten")
            + f'<ul class="wb-news">{"".join(rows)}</ul>' + add_item(ctx, "Meldung") + "</div>")


RENDER = {"hero": b_hero, "text_image": b_text_image, "text": b_text, "cta": b_cta,
          "events": b_events, "cards": b_cards, "sponsors": b_sponsors, "contact": b_contact,
          "form": b_form, "process": b_process, "features": b_features, "gallery": b_gallery, "faq": b_faq, "pricing": b_pricing,
          "hours": b_hours, "stats": b_stats, "quotes": b_quotes, "news": b_news}


# --------------------------------------------------------------------- Seite
def css(design):
    font = model.FONTS.get(design.get("font"), model.FONTS["modern"])[1]
    style = design.get("style") if design.get("style") in model.STYLES else "klar"
    return (CSS + STYLE_CSS.get(style, "")).replace("__P__", design["primary"]).replace(
        "__A__", design["accent"]).replace("__F__", font)


def favicon(design):
    letter = (design.get("site_name") or "?").strip()[:1].upper() or "?"
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'><rect width='64' height='64' "
           f"rx='14' fill='{design['primary']}'/><text x='32' y='44' font-size='36' text-anchor='middle' "
           f"font-family='Arial,sans-serif' font-weight='700' fill='#fff'>{esc(letter)}</text></svg>")
    return "data:image/svg+xml," + quote(svg)


def jsonld(obj):
    return ('<script type="application/ld+json">'
            + json.dumps(obj, ensure_ascii=False).replace("</", "<\\/") + "</script>")


ORG_TYPES = {"verein": "SportsOrganization", "handwerk": "LocalBusiness", "praxis": "LocalBusiness",
             "gastro": "Restaurant", "event": "Organization"}


def structured(site, page, ctx):
    """Organisation auf der Startseite, Veranstaltungen überall, wo Termine stehen."""
    out = []
    d = site["design"]
    if not page["slug"]:
        org = {"@context": "https://schema.org", "@type": ORG_TYPES.get(d.get("kind"), "Organization"),
               "name": d["site_name"]}
        if ctx.site_url:
            org["url"] = ctx.site_url + "/"
        if d.get("logo") and ctx.site_url:
            org["logo"] = ctx.site_url + "/img/" + d["logo"]["src"]
        for p in site["pages"]:
            for b in p["blocks"]:
                if b["type"] == "contact":
                    if b.get("email"):
                        org["email"] = b["email"]
                    if b.get("phone"):
                        org["telephone"] = b["phone"]
                    if b.get("address"):
                        org["address"] = b["address"].replace("\n", ", ")
                    break
        out.append(jsonld(org))
    faq = [{"@type": "Question", "name": it["question"],
            "acceptedAnswer": {"@type": "Answer", "text": it.get("answer") or ""}}
           for b in page["blocks"] if b["type"] == "faq"
           for it in b.get("items") or [] if it.get("question") and it.get("answer")]
    if faq:
        out.append(jsonld({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": faq}))
    for b in page["blocks"]:
        if b["type"] != "events":
            continue
        for it in b.get("items") or []:
            day = fmt_date(it.get("date"))
            if not it.get("title") or not day or day < ctx.today:
                continue
            start = day.isoformat()
            t = (it.get("time") or "").strip()[:5]
            if len(t) == 5 and t[2] in ":." and t[:2].isdigit() and t[3:].isdigit():
                start += f"T{t[:2]}:{t[3:]}"
            ev = {"@context": "https://schema.org", "@type": "Event", "name": it["title"], "startDate": start,
                  "organizer": {"@type": "Organization", "name": d["site_name"]}}
            if it.get("place"):
                ev["location"] = {"@type": "Place", "name": it["place"], "address": it["place"]}
            out.append(jsonld(ev))
    return "".join(out)


def first_image(page):
    for b in page["blocks"]:
        if b.get("image"):
            return b["image"]
        for it in b.get("items") or []:
            if it.get("image"):
                return it["image"]
    return None


# Ohne einen Eintrag mit einem dieser Felder ist der Baustein leer, auch mit Überschrift.
ESSENTIAL = {"features": ("title", "text"), "gallery": ("image",), "faq": ("question",), "pricing": ("name", "price"),
             "hours": ("days", "time"), "stats": ("value",), "quotes": ("text",), "news": ("title",)}


def is_empty(b):
    """Ein Baustein ohne Text, Bild und Eintrag erscheint öffentlich nicht."""
    if b["type"] == "form" or (b["type"] == "quotes" and b.get("collect")):
        return False          # das Formular selbst ist der Inhalt
    if b["type"] == "process":
        return not (b.get("form") or {}).get("fields")     # ohne eingefrorene Felder kein Formular
    if b["type"] in ESSENTIAL:
        need = ESSENTIAL[b["type"]]
        return not any(any(it.get(k) for k in need) for it in b.get("items") or [])
    for f, art in model.BLOCKS[b["type"]]["fields"].items():
        v = b.get(f)
        if art in ("line", "text", "image") and v:
            return False
        if art == "items" and any(any(x for k, x in it.items() if k not in model.IGNORE_EMPTY) for it in v or []):
            return False
    return True


def render_page(site, page, ctx, noindex=False):
    """noindex: eine Seite, die nicht in den Index gehört (Antwort auf das Formular)."""
    d = site["design"]
    ctx.h1_done = False
    ctx.slug = page["slug"]
    ctx.has_privacy = any(p["slug"] == "datenschutz" for p in site["pages"])
    title = d["site_name"] if not page["slug"] else f'{page["title"]} · {d["site_name"]}'
    desc = page.get("description") or ""
    head = [f"<title>{esc(title)}</title>"]
    if desc:
        head.append(f'<meta name="description" content="{esc(desc)}">')
    canonical = (ctx.site_url + "/" + (page["slug"] + "/" if page["slug"] else "")) if ctx.site_url else ""
    v = model.vis(site)
    if noindex:
        head.append('<meta name="robots" content="noindex">')
    elif not ctx.edit:
        if not v["search"]:
            head.append('<meta name="robots" content="noindex">')
        if canonical:
            head.append(f'<link rel="canonical" href="{esc(canonical)}">')
            head.append(f'<meta property="og:url" content="{esc(canonical)}">')
        head.append(f'<meta property="og:title" content="{esc(title)}">')
        head.append('<meta property="og:type" content="website">')
        head.append('<meta property="og:locale" content="de_DE">')
        head.append(f'<meta property="og:site_name" content="{esc(d["site_name"])}">')
        if desc:
            head.append(f'<meta property="og:description" content="{esc(desc)}">')
        img = share_image(site, page)
        if img and ctx.site_url:
            head.append(f'<meta property="og:image" content="{esc(ctx.site_url + "/img/" + img["src"])}">')
            head.append(f'<meta property="og:image:width" content="{img["w"]}">'
                        f'<meta property="og:image:height" content="{img["h"]}">')
            if img.get("alt"):
                head.append(f'<meta property="og:image:alt" content="{esc(img["alt"])}">')
        big = img and ctx.site_url and img["w"] >= 600 and img["w"] >= img["h"] * 1.3
        head.append(f'<meta name="twitter:card" content="{"summary_large_image" if big else "summary"}">')
        if not page["slug"]:
            for k, name in (("verify_google", "google-site-verification"), ("verify_bing", "msvalidate.01")):
                if v[k]:
                    head.append(f'<meta name="{name}" content="{esc(v[k])}">')
        head.append(structured(site, page, ctx))
        if ctx.site_url and feeds.has_news(site):
            head.append(f'<link rel="alternate" type="application/rss+xml" title="{esc(d["site_name"])}" '
                        f'href="{esc(ctx.site_url)}/feed.xml">')
    else:
        head.append('<meta name="robots" content="noindex">')
        head.append(f'<link rel="stylesheet" href="{ctx.assets}inpage.css">')
        head.append(f'<script src="{ctx.assets}inpage.js" defer></script>')

    # Kopfzeile mit Menü
    logo = d.get("logo")
    brand = (image(ctx, logo, "", "48px", "wb-logo", eager=True) if logo and not ctx.edit else
             (f'<img class="wb-logo" src="{esc(ctx.media + logo["src_small"])}" alt="">' if logo else ""))
    nav = []
    for p in site["pages"]:
        if p["slug"] and not p.get("in_menu"):
            continue
        cur = ' aria-current="page"' if p is page else ""
        nav.append(f'<a href="{esc(page_href(ctx, p["slug"]))}"{cur}>{esc(p["title"])}</a>')
    header = (f'<header class="wb-top"><div class="wb-wrap wb-top-in">'
              f'<a class="wb-brand" href="{esc(page_href(ctx, ""))}">{brand}<span>{esc(d["site_name"])}</span></a>'
              f'<nav class="wb-nav" aria-label="Hauptmenü">{"".join(nav)}</nav></div></header>')

    blocks = []
    for i, b in enumerate(page["blocks"]):
        fn = RENDER.get(b["type"])
        if not fn or (not ctx.edit and is_empty(b)):
            continue
        anchor = (' id="kontakt"' if b["type"] == "contact" else
                  f' id="formular-{esc(b["id"])}"' if b["type"] in ("form", "process") else "")
        data = ""
        if ctx.edit:
            data = (f' data-wb-block="{esc(b["id"])}" data-wb-type="{esc(b["type"])}"'
                    f' data-wb-label="{esc(model.BLOCKS[b["type"]]["label"])}"')
            opts = {}
            if b["type"] in model.VARIANTS:
                opts["variant"] = [model.variant(b), model.VARIANTS[b["type"]]]
            if b["type"] not in model.NO_BG:
                opts["bg"] = [b.get("bg") or "", model.BGS]
            if opts:
                data += f' data-wb-opts="{esc(json.dumps(opts, ensure_ascii=False))}"'
        bg = f' wb-bg-{b["bg"]}' if b.get("bg") in ("soft", "tint", "dark") and b["type"] not in model.NO_BG else ""
        blocks.append(f'<section class="wb-b wb-b-{b["type"]}{bg}"{anchor}{data}>{fn(ctx, b, i == 0)}</section>')
    if ctx.edit and not blocks:
        blocks.append('<section class="wb-b wb-empty"><div class="wb-wrap">Ziehen Sie einen Baustein hierher '
                      'oder klicken Sie links auf einen.</div></section>')

    legal = " · ".join(f'<a href="{esc(page_href(ctx, p["slug"]))}">{esc(p["title"])}</a>'
                       for p in site["pages"] if p["slug"] in model.LEGAL)
    foot_txt = d.get("footer") or f'© {ctx.today.year} {d["site_name"]}'
    footer = (f'<footer class="wb-foot"><div class="wb-wrap wb-foot-in"><span>{esc(foot_txt)}</span>'
              f'<span>{legal}</span></div></footer>')
    return ('<!doctype html><html lang="de"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="theme-color" content="{esc(d["primary"])}">'
            f'<link rel="icon" href="{favicon(d)}">'
            + "".join(head) + f"<style>{css(d)}</style></head>"
            + (f'<body data-wb-edit data-wb-page="{esc(page["slug"])}">' if ctx.edit else "<body>")
            + ('<div class="wb-testband" role="note">Testfassung – nicht öffentlich</div>' if ctx.test else "")
            + header + '<main>' + "".join(blocks) + '</main>' + footer + "</body></html>")


def render_message(site, title, text, back_title, back_href):
    """Eine Antwortseite im Design der Seite (Danke, oder was nicht ging)."""
    page = {"slug": "_form", "title": title, "description": "", "in_menu": False,
            "blocks": [{"id": "m", "type": "cta", "title": title, "text": text,
                        "button_text": back_title, "button_link": back_href}]}
    return render_page(site, page, Ctx(edit=False), noindex=True)


def render_placeholder():
    return ('<!doctype html><html lang="de"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="robots" content="noindex"><title>Hier entsteht eine Webseite</title>'
            '<style>body{font:18px/1.5 system-ui,sans-serif;display:grid;place-items:center;min-height:90vh;'
            'color:#334155;margin:0}</style></head><body><p>Hier entsteht eine Webseite.</p></body></html>')


def share_image(site, page):
    """Das Bild, das beim Teilen eines Links erscheint: das Vorschaubild der Seite
    (Sichtbarkeit), sonst das erste Bild der Seite, sonst das Logo."""
    return model.vis(site)["share_image"] or first_image(page) or site["design"].get("logo")


# Bekannte Leser für KI-Dienste. TRAIN sammelt zum Lernen, ANSWER holt eine Seite,
# um eine Frage mit Quelle zu beantworten. Dieselben Namen und Zwecke wie der Schalter
# „KI-Abrufer“ der Plattform am Tor (oaap-reference site_stats.AI_ROBOTS, RFC-0140),
# damit beide dasselbe meinen; ändert sich die Liste dort, hier nachziehen.
AI_TRAIN = ("GPTBot", "ClaudeBot", "anthropic-ai", "CCBot", "Bytespider", "Amazonbot", "meta-externalagent",
            "Google-Extended", "cohere-ai", "Applebot-Extended")
AI_ANSWER = ("OAI-SearchBot", "ChatGPT-User", "Claude-User", "Claude-SearchBot", "PerplexityBot", "Perplexity-User",
             "MistralAI-User")


def robots_txt(site, site_url):
    """robots.txt der veröffentlichten Fassung; site None = noch nie veröffentlicht."""
    v = model.vis(site) if site else model.VISIBILITY
    if not v["search"]:
        return "# Diese Seite soll (noch) nicht gefunden werden.\nUser-agent: *\nDisallow: /\n"
    out = []
    blocked = AI_TRAIN + AI_ANSWER if v["ai"] == "no" else AI_TRAIN if v["ai"] == "answers" else ()
    if blocked:
        out.append("# KI-Dienste: " + ("nein" if v["ai"] == "no" else "nur für Antworten, nicht zum Lernen"))
        out += [f"User-agent: {b}" for b in blocked]
        out += ["Disallow: /", ""]
    out += ["User-agent: *", "Allow: /", "Disallow: /edit/"]
    if site_url:
        out.append(f"Sitemap: {site_url.rstrip('/')}/sitemap.xml")
    return "\n".join(out) + "\n"


def md(s):
    """Eine Zeile für Markdown: keine Zeilenumbrüche, keine Klammern, die einen Link brechen."""
    return " ".join(str(s or "").split()).replace("[", "(").replace("]", ")")


def llms_txt(site, site_url, today=None):
    """/llms.txt (llmstxt.org): eine kurze Karte der Seite für KI-Assistenten –
    wer, was, welche Seiten, nächste Termine, Kontakt. "" wenn KI-Dienste nein sagen."""
    v = model.vis(site)
    if not v["search"] or v["ai"] == "no":
        return ""
    today = today or datetime.date.today()
    d = site["design"]
    base = site_url.rstrip("/") if site_url else ""
    url = lambda slug: base + "/" + (slug + "/" if slug else "")         # noqa: E731
    home = site["pages"][0]
    out = [f"# {md(d['site_name'])}", ""]
    if home.get("description"):
        out += [f"> {md(home['description'])}", ""]
    main = [pg for pg in site["pages"] if pg["slug"] not in model.LEGAL]
    out.append("## Seiten")
    out += [f"- [{md(pg['title'])}]({url(pg['slug'])})" + (f": {md(pg['description'])}" if pg.get("description") else "")
            for pg in main]
    events = []
    for pg in site["pages"]:
        for b in pg["blocks"]:
            if b["type"] != "events":
                continue
            for it in b.get("items") or []:
                try:
                    day = datetime.date.fromisoformat(it.get("date") or "")
                except ValueError:
                    continue
                if it.get("title") and day >= today:
                    events.append((day, it))
    if events:
        out += ["", "## Nächste Termine"]
        for day, it in sorted(events, key=lambda e: (e[0], e[1].get("time") or ""))[:10]:
            extra = ", ".join(md(x) for x in (it.get("time"), it.get("place")) if x)
            out.append(f"- {day.strftime('%d.%m.%Y')}: {md(it['title'])}" + (f" ({extra})" if extra else ""))
    contact = next((b for pg in site["pages"] for b in pg["blocks"] if b["type"] == "contact"
                    and (b.get("address") or b.get("email") or b.get("phone"))), None)
    if contact:
        out += ["", "## Kontakt"]
        if contact.get("address"):
            out.append(f"- Adresse: {md(contact['address'].replace(chr(10), ', '))}")
        if contact.get("email"):
            out.append(f"- E-Mail: {md(contact['email'])}")
        if contact.get("phone"):
            out.append(f"- Telefon: {md(contact['phone'])}")
        if contact.get("hours"):
            out.append(f"- Zeiten: {md(contact['hours'].replace(chr(10), '; '))}")
    legal = [pg for pg in site["pages"] if pg["slug"] in model.LEGAL]
    if legal:
        out += ["", "## Optional"] + [f"- [{md(pg['title'])}]({url(pg['slug'])})" for pg in legal]
    return "\n".join(out) + "\n"


def sitemap(site, site_url):
    if not site_url:
        return ""
    urls = "".join(f"<url><loc>{esc(site_url.rstrip('/') + '/' + (p['slug'] + '/' if p['slug'] else ''))}</loc></url>"
                   for p in site["pages"])
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>')


# ------------------------------------------------------------------ Prüfung
def checks(site, page, site_url="", cases=None):
    """Ampel je Seite (Odoo „Optimize SEO“): [(Stufe, Satz)], Stufe ok|warn|err.
    cases: was die App über die Vorgänge weiß (Ctx.cases), None = nicht prüfen."""
    out = []
    title = page["title"] if page["slug"] else site["design"]["site_name"]
    n = len(title) + (0 if not page["slug"] else len(site["design"]["site_name"]) + 3)
    out.append(("ok" if 15 <= n <= 60 else "warn",
                f"Titel im Suchergebnis: {n} Zeichen" + ("" if 15 <= n <= 60 else " (gut sind 15–60)")))
    dl = len(page.get("description") or "")
    if not dl:
        out.append(("err", "Beschreibung fehlt – Suchmaschinen zeigen sonst irgendeinen Satz."))
    else:
        out.append(("ok" if 70 <= dl <= 160 else "warn",
                    f"Beschreibung: {dl} Zeichen" + ("" if 70 <= dl <= 160 else " (gut sind 70–160)")))
    ctx = Ctx(edit=False)
    html_ = "".join(RENDER[b["type"]](ctx, b, False) for b in page["blocks"] if b["type"] in RENDER)
    h1 = html_.count("<h1")
    out.append(("ok", "Genau eine Hauptüberschrift") if h1 == 1 else
               ("err", "Keine Hauptüberschrift – der erste Baustein braucht einen Titel.") if h1 == 0 else
               ("warn", f"{h1} Hauptüberschriften"))
    missing = 0
    for b in page["blocks"]:
        imgs = [b.get("image")] + [it.get("image") for it in b.get("items") or []
                                   if not (b["type"] == "sponsors" and it.get("name"))]
        missing += sum(1 for im in imgs if im and not im.get("alt"))
    if missing:
        out.append(("warn", f"{missing} Bild(er) ohne Beschreibung (Alt-Text) – Bild anklicken, „Beschreibung“."))
    elif any(b.get("image") or any(it.get("image") for it in b.get("items") or []) for b in page["blocks"]):
        out.append(("ok", "Alle Bilder beschrieben"))
    if not page["blocks"]:
        out.append(("err", "Die Seite ist leer."))
    if page["slug"] == "impressum":
        txt = " ".join(b.get("text") or "" for b in page["blocks"])
        if "…" in txt or "Name des Vereins" in txt:
            out.append(("err", "Das Impressum enthält noch Platzhalter."))
    dump = json.dumps(page["blocks"], ensure_ascii=False)
    left = [m for m in model.SAMPLE_MARKERS if m in dump]
    if left:
        out.append(("warn", f"Noch Beispielangaben aus der Vorlage: „{left[0]}“"
                            + (f" und {len(left) - 1} weitere" if len(left) > 1 else "") + " – bitte ersetzen."))
    forms = [b for b in page["blocks"] if b["type"] == "form"]
    if forms and cases is not None:
        if not cases.get("ok"):
            out.append(("err", "Das Formular kann gerade keine Vorgänge anlegen – Nachrichten bleiben "
                               "in der App liegen."))
        else:
            gone = [b["queue"] for b in forms if b.get("queue") and b["queue"] not in (cases.get("queues") or {})]
            out.append(("warn", f"Eingang „{gone[0]}“ gibt es nicht – Nachrichten landen im Standard-Eingang.")
                       if gone else ("ok", "Nachrichten aus dem Formular werden Vorgänge"))
    procs = [b for b in page["blocks"] if b["type"] == "process"]
    if procs and cases is not None:
        known = {x.get("key"): x for x in cases.get("forms") or []} if cases.get("ok") else None
        for b in procs:
            if not b.get("process"):
                out.append(("err", "Prozessformular ohne Prozess – es erscheint nicht auf der Seite."))
            elif known is None:
                out.append(("err" if not b.get("form") else "warn",
                            "Die Vorgänge sind gerade nicht erreichbar – " + (
                                "das Prozessformular erscheint erst, wenn sie es wieder sind."
                                if not b.get("form") else "beim Veröffentlichen bleibt die bisherige Feldliste.")))
            elif b["process"] not in known:
                out.append(("err", f"Der Prozess „{b['process']}“ hat kein öffentliches Startformular (mehr) – "
                                   "das Formular erscheint nach dem Veröffentlichen nicht."))
            else:
                x = known[b["process"]]
                old = b.get("form") or {}
                if old and old.get("version") != x.get("version"):
                    out.append(("warn", f"„{x.get('name')}“ hat eine neue Version {x.get('version')} – bitte neu "
                                        "veröffentlichen (die alte wird noch 30 Tage angenommen)."))
                else:
                    out.append(("ok", f"Das Formular startet den Prozess „{x.get('name') or x['key']}“"))
    voices = [b for b in page["blocks"] if b["type"] == "quotes" and b.get("collect")]
    if voices and cases is not None:
        if not cases.get("ok"):
            out.append(("warn", "Neue Stimmen werden gerade keine Vorgänge – Sie sehen sie trotzdem im Reiter "
                                "„Stimmen“."))
        else:
            gone = [b["queue"] for b in voices if b.get("queue") and b["queue"] not in (cases.get("queues") or {})]
            out.append(("warn", f"Eingang „{gone[0]}“ gibt es nicht – neue Stimmen landen im Standard-Eingang.")
                       if gone else ("ok", "Neue Stimmen werden Vorgänge und warten auf Ihre Freigabe"))
    if page["slug"] == "datenschutz" and any(b["type"] == "quotes" and b.get("collect")
                                             for p in site["pages"] for b in p["blocks"]):
        txt = " ".join((b.get("text") or "") + " " + (b.get("title") or "") for b in page["blocks"]).lower()
        if "stimme" not in txt and "bewertung" not in txt:
            out.append(("warn", "Besucher können Stimmen abgeben – die Datenschutzerklärung sollte das nennen."))
    if page["slug"] == "datenschutz" and any(b["type"] in ("form", "process") for p in site["pages"] for b in p["blocks"]):
        txt = " ".join((b.get("text") or "") + " " + (b.get("title") or "") for b in page["blocks"])
        if "formular" not in txt.lower():
            out.append(("warn", "Die Seite hat ein Kontaktformular – die Datenschutzerklärung sollte es nennen."))
    if not site_url:
        out.append(("warn", "Öffentliche Adresse unbekannt – ohne sie fehlen Canonical und Sitemap."))
    v = model.vis(site)
    if not v["search"]:
        out.append(("warn", "Suchmaschinen sind ausgesperrt (Reiter „Sichtbarkeit“) – niemand findet die Seite."))
    elif not page["slug"] and not share_image(site, page):
        out.append(("warn", "Kein Bild für geteilte Links – im Reiter „Sichtbarkeit“ eins wählen."))
    return out


CSS = """
:root{--p:__P__;--a:__A__;--f:__F__;--fh:var(--f);--hw:700;--ink:#0f172a;--mut:#64748b;--bg:#fff;--soft:#f1f5f9;
--line:#e2e8f0;--r:14px;--btnr:999px;--sec:72px}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;font-family:var(--f);color:var(--ink);background:var(--bg);line-height:1.6;font-size:17px;
-webkit-font-smoothing:antialiased}
img{max-width:100%;height:auto;display:block}a{color:var(--p)}
.wb-wrap{max-width:1120px;margin:0 auto;padding:0 24px}.wb-narrow{max-width:760px}.wb-center{text-align:center}
h1,h2,h3{font-family:var(--fh);font-weight:var(--hw);line-height:1.15;margin:0 0 .5em;letter-spacing:-.01em}
h1{font-size:clamp(2rem,5vw,3.4rem)}h2{font-size:clamp(1.5rem,3vw,2.2rem)}h3{font-size:1.15rem;margin:0 0 .3em}
p{margin:0 0 1em}.wb-muted{color:var(--mut)}
.wb-intro{font-size:1.1rem;color:var(--mut);max-width:60ch;margin:-.2em 0 1.6em}.wb-intro p{margin:0 0 .5em}
.wb-b{padding:var(--sec) 0}.wb-b+.wb-b{padding-top:24px}.wb-b-hero,.wb-b-cta{padding:0!important}
.wb-b-hero+.wb-b,.wb-b-cta+.wb-b,.wb-b[class*=wb-bg-]+.wb-b{padding-top:var(--sec)}
.wb-b[class*=wb-bg-]{padding:var(--sec) 0}
.wb-bg-soft{background:var(--soft)}.wb-bg-tint{background:color-mix(in srgb,var(--p) 9%,var(--bg))}
.wb-bg-soft>*,.wb-bg-tint>*{--soft:#fff}
.wb-bg-dark{background:#0f172a;color:#f1f5f9;--bg:#1e293b;--ink:#f8fafc;--mut:#94a3b8;--soft:rgba(255,255,255,.07);--line:rgba(255,255,255,.14)}
.wb-bg-dark a{color:color-mix(in srgb,var(--a) 70%,#fff)}
.wb-top{position:sticky;top:0;z-index:10;background:color-mix(in srgb,var(--bg) 92%,transparent);backdrop-filter:blur(8px);
border-bottom:1px solid var(--line)}
.wb-top-in{display:flex;align-items:center;gap:24px;min-height:64px;flex-wrap:wrap}
.wb-brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:1.1rem;color:var(--ink);
text-decoration:none;margin-right:auto}.wb-logo{width:40px;height:40px;object-fit:contain}
.wb-nav{display:flex;gap:4px;flex-wrap:wrap}.wb-nav a{padding:8px 12px;border-radius:var(--btnr);color:var(--ink);
text-decoration:none;font-weight:500}.wb-nav a:hover{background:var(--soft)}
.wb-nav a[aria-current]{background:var(--p);color:#fff}
.wb-hero{position:relative;background:var(--p);color:#fff;overflow:hidden}
.wb-hero-in{position:relative;padding:120px 24px 110px;max-width:1120px}
.wb-hero-bg{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.wb-hero-full:not(.wb-hero-img),.wb-hero-center:not(.wb-hero-img){background:radial-gradient(circle at 85% 15%,
color-mix(in srgb,var(--a) 55%,transparent),transparent 45%),linear-gradient(135deg,var(--p),color-mix(in srgb,var(--p) 65%,#000))}
.wb-hero-img::after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,rgba(0,0,0,.62),rgba(0,0,0,.15))}
.wb-hero-img .wb-hero-in{z-index:1}.wb-hero h1{max-width:16ch}
.wb-hero-center .wb-hero-in{text-align:center;padding:150px 24px 140px}.wb-hero-center h1,.wb-hero-center .wb-lead{margin-left:auto;
margin-right:auto}.wb-hero-center.wb-hero-img::after{background:rgba(0,0,0,.5)}
.wb-hero-split{background:var(--soft);color:var(--ink)}
.wb-hs{display:grid;grid-template-columns:1.05fr 1fr;gap:56px;align-items:center;padding-top:72px;padding-bottom:72px}
.wb-hs .wb-lead{color:var(--mut)}.wb-hs-pic{width:100%;aspect-ratio:4/3;object-fit:cover;border-radius:var(--r);
box-shadow:0 30px 60px -30px rgba(15,23,42,.45)}
.wb-hs-deco{aspect-ratio:4/3;border-radius:var(--r);background:radial-gradient(circle at 30% 30%,
color-mix(in srgb,var(--a) 80%,#fff),transparent 55%),linear-gradient(135deg,var(--p),color-mix(in srgb,var(--p) 55%,var(--a)))}
.wb-lead{font-size:1.25rem;max-width:44ch;opacity:.95;margin-bottom:1.6em}.wb-lead p{margin:0 0 .6em}
.wb-btn{display:inline-block;padding:14px 26px;border-radius:var(--btnr);font-weight:700;text-decoration:none;
background:var(--p);color:#fff;transition:transform .15s}.wb-btn:hover{transform:translateY(-2px)}
.wb-btn-accent{background:var(--a);color:#111}.wb-btn-light{background:#fff;color:var(--p)}
.wb-ti{display:grid;grid-template-columns:1fr 1fr;gap:56px;align-items:center}
.wb-ti-left .wb-ti-img{order:-1}.wb-rounded{border-radius:var(--r);box-shadow:0 20px 40px -20px rgba(15,23,42,.35)}
.wb-prose{font-size:1.05rem}
.wb-cta{background:linear-gradient(135deg,var(--p),color-mix(in srgb,var(--p) 70%,var(--a)));color:#fff;
padding:80px 0}.wb-cta .wb-lead{margin-left:auto;margin-right:auto}
.wb-cta-light{background:var(--soft);color:var(--ink)}.wb-cta-light .wb-lead{color:var(--mut)}
.wb-events{list-style:none;margin:0;padding:0;display:grid;gap:12px}
.wb-testband{background:#b45309;color:#fff;text-align:center;font:600 14px/1.2 system-ui,sans-serif;padding:7px 12px}
.wb-ev-sub{margin:18px 0 0;font-size:.9rem}.wb-ev-sub a{color:var(--a)}
.wb-ev{display:flex;gap:18px;align-items:center;padding:14px 18px;border-radius:var(--r);background:var(--soft)}
.wb-ev-date{flex:0 0 64px;text-align:center;background:var(--bg);color:var(--ink);border-radius:10px;padding:6px 0;line-height:1.1;
border-top:4px solid var(--a)}.wb-ev-date b{display:block;font-size:1.5rem}
.wb-bg-dark .wb-ev-date{background:#1e293b}
.wb-ev-date span,.wb-ev-date small{display:block;font-size:.8rem;color:var(--mut);text-transform:uppercase}
.wb-ev>div{flex:1;min-width:0;overflow-wrap:anywhere}.wb-ev strong{display:block;font-size:1.1rem}.wb-ev-meta{color:var(--mut);display:flex;gap:14px;flex-wrap:wrap}
.wb-cards{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:24px}
.wb-card{text-align:center}.wb-card-img{width:100%;aspect-ratio:1;object-fit:cover;border-radius:50%;
margin-bottom:12px}.wb-card strong{display:block}
.wb-cards-square .wb-card-img{border-radius:var(--r);aspect-ratio:4/5}
.wb-sponsors{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:18px}
.wb-sp{display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:110px;padding:18px;
border:1px solid var(--line);border-radius:var(--r);text-align:center}.wb-sp a{color:inherit;text-decoration:none}
.wb-sp-img{max-height:70px;width:auto;object-fit:contain;filter:grayscale(1);opacity:.8;transition:.2s}
.wb-sp:hover .wb-sp-img{filter:none;opacity:1}.wb-sp-name{font-weight:600}
.wb-contact{display:grid;grid-template-columns:1fr 1fr;gap:48px}
.wb-dl{margin:0;display:grid;gap:16px;padding:28px;background:var(--soft);border-radius:var(--r)}
.wb-dl dt{font-size:.8rem;text-transform:uppercase;letter-spacing:.06em;color:var(--mut)}.wb-dl dd{margin:0}
.wb-addr p{margin:0}
.wb-feats{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:20px}
.wb-feat{padding:28px;border-radius:var(--r);background:var(--soft);position:relative}
.wb-feat-ic{display:inline-grid;place-items:center;width:52px;height:52px;border-radius:calc(var(--r) - 2px);font-size:1.5rem;
background:color-mix(in srgb,var(--p) 14%,transparent);color:var(--p);margin-bottom:14px;line-height:1}
.wb-bg-dark .wb-feat-ic{color:#fff}
.wb-feat-tx{color:var(--mut)}.wb-feat-tx p{margin:0 0 .5em}
.wb-feats-list{grid-template-columns:1fr;gap:0}.wb-feats-list .wb-feat{display:flex;gap:20px;background:none;
border-radius:0;border-bottom:1px solid var(--line);padding:22px 0}.wb-feats-list .wb-feat-ic{flex:none;margin:0}
.wb-gal{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px}
.wb-gal figure{margin:0}.wb-gal-img{width:100%;aspect-ratio:4/3;object-fit:cover;border-radius:var(--r)}
.wb-gal figcaption{font-size:.92rem;color:var(--mut);margin-top:6px}
.wb-gal-mosaic{display:block;columns:3 240px;column-gap:14px}.wb-gal-mosaic li{break-inside:avoid;margin-bottom:14px}
.wb-gal-mosaic .wb-gal-img{aspect-ratio:auto}
.wb-faq{display:grid;gap:10px}.wb-faq-i{border:1px solid var(--line);border-radius:var(--r);background:var(--bg);color:var(--ink)}
.wb-faq-q{display:block;padding:18px 22px;font-weight:600;cursor:pointer;list-style:none;position:relative;padding-right:52px}
.wb-faq-q::-webkit-details-marker{display:none}
details.wb-faq-i>.wb-faq-q::after{content:"+";position:absolute;right:22px;top:50%;transform:translateY(-50%);
font-size:1.4rem;color:var(--p);transition:transform .2s}details[open].wb-faq-i>.wb-faq-q::after{transform:translateY(-50%) rotate(45deg)}
.wb-faq-a{padding:0 22px 18px;color:var(--mut)}.wb-faq-a p{margin:0 0 .6em}
.wb-prices{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:20px}
.wb-prices-cards .wb-pr{padding:30px;border:1px solid var(--line);border-radius:var(--r);background:var(--bg);color:var(--ink)}
.wb-prices-cards .wb-pr-head{display:flex;flex-direction:column}.wb-prices-cards .wb-pr-price{font-size:2.1rem;
font-family:var(--fh);color:var(--p);line-height:1.1;margin-top:8px}.wb-pr-dots{display:none}
.wb-prices-cards .wb-pr:nth-child(2){border:2px solid var(--p);box-shadow:0 24px 48px -28px color-mix(in srgb,var(--p) 70%,transparent)}
.wb-pr-f{margin:16px 0 0;padding:0;list-style:none;color:var(--mut)}.wb-pr-f li{padding:4px 0 4px 26px;position:relative}
.wb-pr-f li::before{content:"✓";position:absolute;left:0;color:var(--p);font-weight:700}
.wb-prices-list{grid-template-columns:1fr;gap:18px;max-width:820px}.wb-prices-list .wb-pr-head{display:flex;align-items:baseline;gap:10px}
.wb-prices-list h3{margin:0}.wb-prices-list .wb-pr-dots{display:block;flex:1;border-bottom:2px dotted var(--line)}
.wb-prices-list .wb-pr-price{color:var(--p);white-space:nowrap}.wb-prices-list .wb-pr-f{margin:2px 0 0;white-space:pre-line}
.wb-prices-list .wb-pr-note{font-size:.9rem}
.wb-hours{margin:0;border:1px solid var(--line);border-radius:var(--r);overflow:hidden;background:var(--bg);color:var(--ink)}
.wb-hr{display:flex;justify-content:space-between;gap:16px;padding:14px 22px;flex-wrap:wrap}.wb-hr+.wb-hr{border-top:1px solid var(--line)}
.wb-hr dt{font-weight:600}.wb-hr dd{margin:0;text-align:right}.wb-hr-note{margin-top:14px}.wb-hr-note p{margin:0}
.wb-stats{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:24px;text-align:center}
.wb-stats strong{display:block;font-family:var(--fh);font-size:clamp(2.2rem,4.5vw,3.2rem);line-height:1.1;color:var(--p)}
.wb-stats span{color:var(--mut)}
.wb-stats-color{background:var(--p);color:#fff;padding:56px 0;border-radius:0}.wb-stats-color strong{color:#fff}
.wb-stats-color span{color:rgba(255,255,255,.82)}.wb-b-stats:has(.wb-stats-color){padding:0!important}
.wb-b-stats:has(.wb-stats-color)+.wb-b{padding-top:var(--sec)}
.wb-quotes{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:20px}
.wb-q{margin:0;padding:30px;border-radius:var(--r);background:var(--soft);height:100%}
.wb-q blockquote{margin:0 0 18px;font-size:1.08rem;position:relative}
.wb-q blockquote::before{content:"\\201C";display:block;font-family:Georgia,serif;font-size:3.4rem;line-height:.8;color:var(--a)}
.wb-q blockquote p{margin:0 0 .6em}.wb-q figcaption strong{display:block}
.wb-quotes-big{grid-template-columns:1fr;max-width:820px;margin:0 auto}.wb-quotes-big .wb-q{background:none;text-align:center;padding:10px 0}
.wb-quotes-big blockquote{font-family:var(--fh);font-size:clamp(1.3rem,2.6vw,1.8rem);line-height:1.4}
.wb-stars{margin:0 0 10px;color:var(--a);letter-spacing:.12em;font-size:1.1rem}.wb-stars span{opacity:.25}
.wb-btn-ghost{background:transparent;color:var(--p);border:2px solid currentColor;cursor:pointer}
.wb-voice{margin-top:28px}.wb-voice>summary{list-style:none;display:inline-block}.wb-voice>summary::-webkit-details-marker{display:none}
.wb-voice[open]>summary{margin-bottom:8px}.wb-voice .wb-form{max-width:620px}.wb-voice-edit{margin-top:24px}
.wb-news{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:20px}
.wb-news-i{padding:26px;border-radius:var(--r);border:1px solid var(--line);background:var(--bg);color:var(--ink);height:100%}
.wb-news-i time{display:block;font-size:.85rem;color:var(--a);font-weight:700;text-transform:uppercase;letter-spacing:.06em;margin-bottom:8px}
.wb-form{display:grid;gap:14px;margin-top:8px}.wb-help{font-weight:400;font-size:.85rem;color:var(--mut)}.wb-fl{display:grid;gap:4px;font-weight:600;font-size:.95rem}
.wb-fl input,.wb-fl textarea,.wb-fl select{font:inherit;font-weight:400;padding:12px 14px;border:1px solid #cbd5e1;
border-radius:10px;background:#fff;color:#0f172a;width:100%}.wb-fl input:focus,.wb-fl textarea:focus,.wb-fl select:focus{outline:3px solid
color-mix(in srgb,var(--p) 35%,transparent);border-color:var(--p)}
.wb-consent{display:flex;gap:10px;align-items:flex-start;font-size:.95rem;color:var(--mut)}
.wb-consent input{margin-top:5px;width:18px;height:18px;flex:none}.wb-form .wb-btn{justify-self:start;border:0;
cursor:pointer;font:inherit;font-weight:700}
.wb-hp{position:absolute;left:-10000px;width:1px;height:1px;overflow:hidden}
.wb-foot{margin-top:72px;background:#0f172a;color:#cbd5e1;padding:28px 0;font-size:.95rem}
.wb-foot-in{display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap}.wb-foot a{color:#fff}
@media (max-width:760px){.wb-b{padding:48px 0}.wb-ti,.wb-contact,.wb-hs{grid-template-columns:1fr;gap:28px}
.wb-hs{padding-top:48px;padding-bottom:48px}
.wb-ti-left .wb-ti-img{order:0}.wb-hero-in{padding:80px 24px 72px}.wb-hero-center .wb-hero-in{padding:96px 24px 88px}
.wb-top-in{padding-top:8px;padding-bottom:8px}}
"""

# Die Stile (model.STYLES): was sie vom Grundstil „Klar“ unterscheidet.
STYLE_CSS = {
    "warm": """
:root{--fh:Georgia,'Iowan Old Style','Palatino Linotype',Palatino,serif;--hw:600;--r:22px;--btnr:14px;--bg:#fffbf5;
--soft:#f6eee3;--line:#eadfce;--ink:#2b2118;--mut:#76675a}
h1,h2{letter-spacing:0}.wb-top{border-bottom-color:transparent}
.wb-btn{box-shadow:0 10px 24px -12px color-mix(in srgb,var(--p) 80%,transparent)}
.wb-hero-split{background:linear-gradient(180deg,var(--soft),var(--bg))}
.wb-feat{background:var(--bg);border:1px solid var(--line)}
.wb-feat-ic{border-radius:50%;background:color-mix(in srgb,var(--a) 22%,transparent)}
.wb-foot{background:#2b2118;color:#e7dccd}
""",
    "kraeftig": """
:root{--hw:800;--r:6px;--btnr:6px;--soft:#f4f4f5;--line:#e4e4e7}
h1{font-size:clamp(2.5rem,6.5vw,4.6rem);letter-spacing:-.035em;line-height:1.02}h2{letter-spacing:-.025em;font-size:clamp(1.7rem,3.4vw,2.6rem)}
.wb-wrap>h2::after,.wb-wrap>h1::after,.wb-hs-text>h1::after{content:"";display:block;width:64px;height:6px;background:var(--a);margin-top:16px;border-radius:2px}
.wb-center>h2::after,.wb-hero-center h1::after{margin-left:auto;margin-right:auto}
.wb-top{background:#111827;border:0;backdrop-filter:none}.wb-top .wb-brand,.wb-top .wb-nav a{color:#fff}
.wb-nav a:hover{background:rgba(255,255,255,.14)}.wb-nav a[aria-current]{background:var(--a);color:#111}
.wb-hero-full,.wb-hero-center{clip-path:polygon(0 0,100% 0,100% 90%,0 100%)}
.wb-hero-full .wb-hero-in{padding-bottom:140px}
.wb-btn{text-transform:uppercase;letter-spacing:.07em;font-size:.92rem;font-weight:800}
.wb-feat{border-top:5px solid var(--p);background:var(--bg);box-shadow:0 14px 34px -22px rgba(0,0,0,.4)}
.wb-feats-list .wb-feat{border-top:0;box-shadow:none}
.wb-ev-date{border-top-width:6px}.wb-stats strong{font-weight:800}
.wb-cta{background:var(--ink)}.wb-cta-light{background:var(--a);color:#111}.wb-cta-light .wb-lead{color:#111}
""",
    "elegant": """
:root{--fh:Georgia,'Times New Roman',Times,serif;--hw:400;--r:0px;--btnr:0px;--sec:104px;--soft:#f6f5f2;--line:#e7e5e0;
--ink:#1c1917;--mut:#78716c}
h1,h2{font-weight:400;letter-spacing:.005em}h1{font-size:clamp(2.3rem,5.2vw,4rem)}h3{font-weight:400;font-size:1.3rem}
.wb-top{background:var(--bg)}.wb-top-in{flex-direction:column;gap:6px;padding-top:22px;padding-bottom:14px}
.wb-brand{margin:0 auto;font-family:var(--fh);font-weight:400;font-size:1.45rem;letter-spacing:.14em;text-transform:uppercase}
.wb-nav{justify-content:center}.wb-nav a{text-transform:uppercase;font-size:.78rem;letter-spacing:.16em}
.wb-nav a:hover{background:none;color:var(--p)}.wb-nav a[aria-current]{background:none;color:var(--p);box-shadow:inset 0 -1px 0 var(--p)}
.wb-btn{background:transparent;border:1px solid currentColor;color:var(--p);text-transform:uppercase;letter-spacing:.16em;
font-size:.8rem;font-weight:600;padding:16px 30px}.wb-btn:hover{background:var(--p);color:#fff;transform:none}
.wb-hero .wb-btn,.wb-cta-color .wb-btn{color:#fff}.wb-hero .wb-btn:hover,.wb-cta-color .wb-btn:hover{background:#fff;color:var(--ink)}
.wb-hero-split .wb-btn{color:var(--p)}.wb-hero-split .wb-btn:hover{color:#fff}
.wb-form .wb-btn{border:1px solid var(--p)!important}
.wb-rounded,.wb-hs-pic{box-shadow:none}.wb-lead{font-family:var(--fh);font-style:italic}
.wb-feat{background:none;border-top:1px solid var(--ink);padding:26px 0 0}.wb-feat-ic{background:none;width:auto;height:auto;
font-size:1.6rem;justify-content:start}
.wb-q{background:none;border-left:1px solid var(--p);padding:6px 0 6px 28px}.wb-quotes-big .wb-q{border:0}
.wb-ev{background:none;border-bottom:1px solid var(--line);border-radius:0;padding:18px 0}.wb-ev-date{border-top:0;border:1px solid var(--line)}
.wb-foot{background:var(--bg);color:var(--mut);border-top:1px solid var(--line)}.wb-foot a{color:var(--ink)}
""",
}
