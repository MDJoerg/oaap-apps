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

from . import model

esc = html.escape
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
    img = b.get("image")
    bg = ""
    if img:
        bg = image(ctx, img, "image", "100vw", "wb-hero-bg", eager=first)
    if ctx.edit:   # das Bild liegt unter dem Verlauf; der Knopf führt zu ihm
        bg += ('<button type="button" class="wb-edit-chip wb-hero-pick" '
               + ('data-wb-img-proxy>Hintergrundbild' if img else 'data-wb-img="image">Hintergrundbild wählen')
               + '</button>')
    return (f'<div class="wb-hero{" wb-hero-img" if img else ""}">{bg}<div class="wb-wrap wb-hero-in">'
            + heading(ctx, b.get("title"), "title", "Großer Titel")
            + field(ctx, "div", b.get("text"), "text", "Ein, zwei Sätze, worum es geht", "wb-lead", False)
            + button(ctx, b, "wb-btn wb-btn-accent")
            + "</div></div>")


def b_text_image(ctx, b, first):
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
    return ('<div class="wb-cta"><div class="wb-wrap wb-narrow wb-center">'
            + heading(ctx, b.get("title"), "title", "Machen Sie mit!")
            + field(ctx, "div", b.get("text"), "text", "Ein Satz, warum es sich lohnt", "wb-lead", False)
            + button(ctx, b, "wb-btn wb-btn-light") + "</div></div>")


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
    return ('<div class="wb-wrap">' + heading(ctx, b.get("title"), "title", "Termine")
            + f'<ul class="wb-events">{"".join(rows)}</ul>{empty}' + add_item(ctx, "Termin") + "</div>")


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
            + f'<ul class="wb-cards">{"".join(cards)}</ul>' + add_item(ctx, "Person") + "</div>")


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
            where = (f'<label class="wb-edit-chip wb-form-queue">Nachrichten gehen als Vorgang in: '
                     f'<select data-wb-queue="queue">{sel}</select></label>')
        else:
            why = (c or {}).get("why") or "Die Vorgänge sind gerade nicht erreichbar."
            where = (f'<p class="wb-edit-warn">{esc(why)} Nachrichten bleiben in der App liegen und werden '
                     f'nachgereicht, sobald es geht.</p>')
        if c and c.get("waiting"):
            where += f'<p class="wb-edit-warn">{c["waiting"]} Nachricht(en) warten auf Weitergabe.</p>'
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


RENDER = {"hero": b_hero, "text_image": b_text_image, "text": b_text, "cta": b_cta,
          "events": b_events, "cards": b_cards, "sponsors": b_sponsors, "contact": b_contact,
          "form": b_form}


# --------------------------------------------------------------------- Seite
def css(design):
    font = model.FONTS.get(design.get("font"), model.FONTS["modern"])[1]
    return CSS.replace("__P__", design["primary"]).replace("__A__", design["accent"]).replace("__F__", font)


def favicon(design):
    letter = (design.get("site_name") or "?").strip()[:1].upper() or "?"
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'><rect width='64' height='64' "
           f"rx='14' fill='{design['primary']}'/><text x='32' y='44' font-size='36' text-anchor='middle' "
           f"font-family='Arial,sans-serif' font-weight='700' fill='#fff'>{esc(letter)}</text></svg>")
    return "data:image/svg+xml," + quote(svg)


def jsonld(obj):
    return ('<script type="application/ld+json">'
            + json.dumps(obj, ensure_ascii=False).replace("</", "<\\/") + "</script>")


def structured(site, page, ctx):
    """Organisation auf der Startseite, Veranstaltungen überall, wo Termine stehen."""
    out = []
    d = site["design"]
    if not page["slug"]:
        org = {"@context": "https://schema.org", "@type": "Organization", "name": d["site_name"]}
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


def is_empty(b):
    """Ein Baustein ohne Text, Bild und Eintrag erscheint öffentlich nicht."""
    if b["type"] == "form":
        return False          # das Formular selbst ist der Inhalt
    for f, art in model.BLOCKS[b["type"]]["fields"].items():
        v = b.get(f)
        if art in ("line", "text", "image") and v:
            return False
        if art == "items" and any(any(x for k, x in it.items() if k != "link") for it in v or []):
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
    if noindex:
        head.append('<meta name="robots" content="noindex">')
    elif not ctx.edit:
        if canonical:
            head.append(f'<link rel="canonical" href="{esc(canonical)}">')
            head.append(f'<meta property="og:url" content="{esc(canonical)}">')
        head.append(f'<meta property="og:title" content="{esc(title)}">')
        head.append('<meta property="og:type" content="website">')
        head.append(f'<meta property="og:site_name" content="{esc(d["site_name"])}">')
        if desc:
            head.append(f'<meta property="og:description" content="{esc(desc)}">')
        img = first_image(page)
        if img and ctx.site_url:
            head.append(f'<meta property="og:image" content="{esc(ctx.site_url + "/img/" + img["src"])}">')
        head.append(structured(site, page, ctx))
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
                  f' id="formular-{esc(b["id"])}"' if b["type"] == "form" else "")
        data = (f' data-wb-block="{esc(b["id"])}" data-wb-type="{esc(b["type"])}"'
                f' data-wb-label="{esc(model.BLOCKS[b["type"]]["label"])}"') if ctx.edit else ""
        blocks.append(f'<section class="wb-b wb-b-{b["type"]}"{anchor}{data}>{fn(ctx, b, i == 0)}</section>')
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
    forms = [b for b in page["blocks"] if b["type"] == "form"]
    if forms and cases is not None:
        if not cases.get("ok"):
            out.append(("err", "Das Formular kann gerade keine Vorgänge anlegen – Nachrichten bleiben "
                               "in der App liegen."))
        else:
            gone = [b["queue"] for b in forms if b.get("queue") and b["queue"] not in (cases.get("queues") or {})]
            out.append(("warn", f"Eingang „{gone[0]}“ gibt es nicht – Nachrichten landen im Standard-Eingang.")
                       if gone else ("ok", "Nachrichten aus dem Formular werden Vorgänge"))
    if page["slug"] == "datenschutz" and any(b["type"] == "form" for p in site["pages"] for b in p["blocks"]):
        txt = " ".join((b.get("text") or "") + " " + (b.get("title") or "") for b in page["blocks"])
        if "formular" not in txt.lower():
            out.append(("warn", "Die Seite hat ein Kontaktformular – die Datenschutzerklärung sollte es nennen."))
    if not site_url:
        out.append(("warn", "Öffentliche Adresse unbekannt – ohne sie fehlen Canonical und Sitemap."))
    return out


CSS = """
:root{--p:__P__;--a:__A__;--f:__F__;--ink:#0f172a;--mut:#64748b;--bg:#fff;--soft:#f1f5f9;--r:14px}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;font-family:var(--f);color:var(--ink);background:var(--bg);line-height:1.6;font-size:17px;
-webkit-font-smoothing:antialiased}
img{max-width:100%;height:auto;display:block}a{color:var(--p)}
.wb-wrap{max-width:1120px;margin:0 auto;padding:0 24px}.wb-narrow{max-width:760px}.wb-center{text-align:center}
h1,h2{line-height:1.15;margin:0 0 .5em;letter-spacing:-.01em}h1{font-size:clamp(2rem,5vw,3.4rem)}
h2{font-size:clamp(1.5rem,3vw,2.2rem)}p{margin:0 0 1em}.wb-muted{color:var(--mut)}
.wb-b{padding:72px 0}.wb-b+.wb-b{padding-top:24px}.wb-b-hero,.wb-b-cta{padding:0!important}
.wb-b-hero+.wb-b,.wb-b-cta+.wb-b{padding-top:72px}
.wb-top{position:sticky;top:0;z-index:10;background:rgba(255,255,255,.92);backdrop-filter:blur(8px);
border-bottom:1px solid #e2e8f0}
.wb-top-in{display:flex;align-items:center;gap:24px;min-height:64px;flex-wrap:wrap}
.wb-brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:1.1rem;color:var(--ink);
text-decoration:none;margin-right:auto}.wb-logo{width:40px;height:40px;object-fit:contain}
.wb-nav{display:flex;gap:4px;flex-wrap:wrap}.wb-nav a{padding:8px 12px;border-radius:999px;color:var(--ink);
text-decoration:none;font-weight:500}.wb-nav a:hover{background:var(--soft)}
.wb-nav a[aria-current]{background:var(--p);color:#fff}
.wb-hero{position:relative;background:var(--p);color:#fff;overflow:hidden}
.wb-hero-in{position:relative;padding:120px 24px 110px;max-width:1120px}
.wb-hero-bg{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.wb-hero-img::after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,rgba(0,0,0,.62),rgba(0,0,0,.15))}
.wb-hero-img .wb-hero-in{z-index:1}.wb-hero h1{max-width:16ch}
.wb-lead{font-size:1.25rem;max-width:44ch;opacity:.95;margin-bottom:1.6em}.wb-lead p{margin:0 0 .6em}
.wb-btn{display:inline-block;padding:14px 26px;border-radius:999px;font-weight:700;text-decoration:none;
background:var(--p);color:#fff;transition:transform .15s}.wb-btn:hover{transform:translateY(-2px)}
.wb-btn-accent{background:var(--a);color:#111}.wb-btn-light{background:#fff;color:var(--p)}
.wb-ti{display:grid;grid-template-columns:1fr 1fr;gap:56px;align-items:center}
.wb-ti-left .wb-ti-img{order:-1}.wb-rounded{border-radius:var(--r);box-shadow:0 20px 40px -20px rgba(15,23,42,.35)}
.wb-prose{font-size:1.05rem}
.wb-cta{background:linear-gradient(135deg,var(--p),color-mix(in srgb,var(--p) 70%,var(--a)));color:#fff;
padding:80px 0}.wb-cta .wb-lead{margin-left:auto;margin-right:auto}
.wb-events{list-style:none;margin:0;padding:0;display:grid;gap:12px}
.wb-ev{display:flex;gap:18px;align-items:center;padding:14px 18px;border-radius:var(--r);background:var(--soft)}
.wb-ev-date{flex:0 0 64px;text-align:center;background:#fff;border-radius:10px;padding:6px 0;line-height:1.1;
border-top:4px solid var(--a)}.wb-ev-date b{display:block;font-size:1.5rem}
.wb-ev-date span,.wb-ev-date small{display:block;font-size:.8rem;color:var(--mut);text-transform:uppercase}
.wb-ev>div{flex:1;min-width:0;overflow-wrap:anywhere}.wb-ev strong{display:block;font-size:1.1rem}.wb-ev-meta{color:var(--mut);display:flex;gap:14px;flex-wrap:wrap}
.wb-cards{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:24px}
.wb-card{text-align:center}.wb-card-img{width:100%;aspect-ratio:1;object-fit:cover;border-radius:50%;
margin-bottom:12px}.wb-card strong{display:block}
.wb-sponsors{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:18px}
.wb-sp{display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:110px;padding:18px;
border:1px solid #e2e8f0;border-radius:var(--r);text-align:center}.wb-sp a{color:inherit;text-decoration:none}
.wb-sp-img{max-height:70px;width:auto;object-fit:contain;filter:grayscale(1);opacity:.8;transition:.2s}
.wb-sp:hover .wb-sp-img{filter:none;opacity:1}.wb-sp-name{font-weight:600}
.wb-contact{display:grid;grid-template-columns:1fr 1fr;gap:48px}
.wb-dl{margin:0;display:grid;gap:16px;padding:28px;background:var(--soft);border-radius:var(--r)}
.wb-dl dt{font-size:.8rem;text-transform:uppercase;letter-spacing:.06em;color:var(--mut)}.wb-dl dd{margin:0}
.wb-addr p{margin:0}
.wb-form{display:grid;gap:14px;margin-top:8px}.wb-fl{display:grid;gap:4px;font-weight:600;font-size:.95rem}
.wb-fl input,.wb-fl textarea{font:inherit;font-weight:400;padding:12px 14px;border:1px solid #cbd5e1;
border-radius:10px;background:#fff;width:100%}.wb-fl input:focus,.wb-fl textarea:focus{outline:3px solid
color-mix(in srgb,var(--p) 35%,transparent);border-color:var(--p)}
.wb-consent{display:flex;gap:10px;align-items:flex-start;font-size:.95rem;color:var(--mut)}
.wb-consent input{margin-top:5px;width:18px;height:18px;flex:none}.wb-form .wb-btn{justify-self:start;border:0;
cursor:pointer;font:inherit;font-weight:700}
.wb-hp{position:absolute;left:-10000px;width:1px;height:1px;overflow:hidden}
.wb-foot{margin-top:72px;background:#0f172a;color:#cbd5e1;padding:28px 0;font-size:.95rem}
.wb-foot-in{display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap}.wb-foot a{color:#fff}
@media (max-width:760px){.wb-b{padding:48px 0}.wb-ti,.wb-contact{grid-template-columns:1fr;gap:28px}
.wb-ti-left .wb-ti-img{order:0}.wb-hero-in{padding:80px 24px 72px}.wb-top-in{padding-top:8px;padding-bottom:8px}}
"""
