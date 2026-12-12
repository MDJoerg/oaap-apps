# Webbaukasten (`webbau`) – Prototyp

I-84 (program/capability-ideas.md), nach dem Vorbild des Odoo-Website-Builders. Noch kein RFC,
nicht im Store-Katalog.

## Was die App tut

- **`/edit/` (nur admin):** die echte Seite in einem Rahmen. Texte werden direkt auf der Seite
  geändert, Bausteine aus der Palette hineingezogen oder angeklickt, je Baustein gibt es
  ↑ ↓ ⧉ ✕ und Ziehen. Bilder verkleinert der Browser vor dem Hochladen (1600 und 800 px,
  WebP, sonst JPEG). Design (Name, Farben, Schrift, Logo, Fußzeile) gilt für alle Seiten.
  Reiter „Seite“: Name, Adresse, Beschreibung, Vorschau des Suchergebnisses, Ampel.
- **`/` (öffentlich):** die zuletzt veröffentlichte Fassung als fertiges HTML ohne Skript:
  Canonical, Open Graph, JSON-LD (Organisation, Veranstaltungen), Sitemap, robots.txt, Bilder
  mit Maßen/srcset/lazy, Impressum und Datenschutz in jeder Fußzeile. Vergangene Termine
  und leere Bausteine fallen beim Veröffentlichen heraus.
- **Bausteine:** Kopf mit Bild, Text mit Bild, Text, Termine, Personen, Sponsoren, Aufruf,
  Kontakt. Ein Renderer (`webbau/render.py`) für Vorschau und Veröffentlichung.
- **`/mcp` (Termine aus dem Chat):** `webbau_events_list`, `webbau_status` (lesend),
  `webbau_event_add`, `webbau_event_update`, `webbau_event_delete`, `webbau_publish`
  (schreibend, nur Administration des Mandanten). Änderungen landen im Entwurf; ein Termin
  wird über Baustein + Position + bisherigen Titel (`title_was`) angesprochen, damit nie
  der falsche geändert wird. Vorlage `assistants/webbau-termine.json`: jedes schreibende
  Werkzeug hakt die Verwaltung einzeln an (RFC-0119 D13). Route `user`, weil das Gateway
  den Katalog mit seinem eigenen Konto liest (RFC-0073 D15).

## Ablage

`/data/site.json` (Entwurf), `/data/media/` (Bilder), `/data/public/` (veröffentlicht, in
einem Zug ausgetauscht), `/data/history/` (die letzten 20 veröffentlichten Fassungen).

## Einrichten

```
oaap app install <oaap-apps> --path apps/webbau --name <name> --tenant <t>
```

`WEBBAU_SITE_URL` setzen, wenn die Seite unter einer eigenen Domain läuft; sonst nimmt die
App den ersten Namen der Instanz.

## Tests

```
py -3 test_webbau.py
```

## Offen (vor einem RFC)

Fassungen im Forgejo des Mandanten, Termine aus Daten des Mandanten, Kontaktformular als
Vorgang, mehrere Designs, Rückgängig.
