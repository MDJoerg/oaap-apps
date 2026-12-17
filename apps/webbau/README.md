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
  Kontakt, Kontaktformular. Ein Renderer (`webbau/render.py`) für Vorschau und Veröffentlichung.
- **`/mcp` (Termine und Stimmen aus dem Chat):** `webbau_events_list`, `webbau_status` (lesend),
  `webbau_event_add`, `webbau_event_update`, `webbau_event_delete`, `webbau_publish`
  (schreibend, nur Administration des Mandanten). Änderungen landen im Entwurf; ein Termin
  wird über Baustein + Position + bisherigen Titel (`title_was`) angesprochen, damit nie
  der falsche geändert wird. Vorlage `assistants/webbau-termine.json`: jedes schreibende
  Werkzeug hakt die Verwaltung einzeln an (RFC-0119 D13). Route `user`, weil das Gateway
  den Katalog mit seinem eigenen Konto liest (RFC-0073 D15).

- **Kontaktformular (0.3.0):** veröffentlicht ein echtes Formular ohne Skript (Name, E-Mail,
  Telefon freiwillig, Nachricht, Zustimmung mit Link auf Datenschutz). `POST /_form/send`
  (öffentlich) prüft und legt über die eigene Tür `/platform/cases/submit` (Manifest
  `cases: {submit: true}`, `OAAP_CASES_KEY`, runtime 2.24) einen Vorgang der Art „Frage“ an –
  im Eingang, den der Baustein nennt (im Editor aus der Liste der Eingänge gewählt, leer =
  Standard). Bezug `object {kind: webbau.form, id: <seite>/<baustein>}`. Danach 303 auf
  `/_form/danke` (Danke-Text des Bausteins, `noindex`). Sind die Vorgänge nicht erreichbar,
  wartet die Nachricht in `/data/outbox/` und wird alle 5 Minuten nachgereicht; der Editor
  zeigt, wie viele warten. Gegen Spam: Köderfeld (gefüllt → still verworfen), nur Formulare
  der veröffentlichten Fassung, 5 je Absender in 10 Minuten und 60 je Stunde insgesamt (der
  Absender nur als Prüfsumme im Speicher), höchstens 3 Links. Ampel: rot ohne Vorgänge, gelb
  bei unbekanntem Eingang, gelb, wenn die Datenschutzerklärung das Formular nicht nennt.

- **Rückgängig und Fassungen (0.4.0):** jede Änderung am Entwurf – im Editor und aus dem Chat –
  legt den vorherigen Inhalt ab (`webbau/undo.py`, 50 Schritte, `/data/undo.json`, übersteht
  einen Neustart). Tippen in einem Feld wird innerhalb von 20 s zu einem Schritt. Rückgängig
  bringt Seiten und Design zurück, nie `rev` oder `published`: was öffentlich ist, bleibt es
  bis zum nächsten Veröffentlichen. ↶ ↷ in der Leiste, Strg+Z / Strg+Y (in einem Textfeld
  nimmt der Browser Buchstaben zurück); Getipptes, das noch nicht gespeichert ist, schreibt
  Rückgängig erst weg und nimmt es dann zurück. Reiter **Fassungen**: die letzten 20
  Veröffentlichungen mit Zeit und Person, „In den Entwurf holen“ (selbst rückgängig zu machen).
  `POST /edit/api/undo|redo|restore`, `GET /edit/api/versions`. Der Stapel gilt für alle
  Bearbeitenden gemeinsam.

- **Schnellstart, Stile, Bausteine (0.5.0):** ein Assistent beim ersten Öffnen (und unter
  „Design“ jederzeit): **Thema** (Verein, Handwerk und Betrieb, Praxis und Kanzlei,
  Gastronomie, Veranstaltung) → **Stil** (Klar, Warm, Kräftig, Elegant; Vorschau = die echte
  Startseite, `GET /edit/template-preview`) → **Name, Ort, Logo, Farben** (aus dem Logo
  vorgeschlagen, im Browser gerechnet). `POST /edit/api/start` legt alle Unterseiten mit
  Beispieltexten, Seitenbeschreibungen und Terminen in der Zukunft an (`webbau/templates.py`);
  das ist ein Schritt für Rückgängig, öffentlich ändert sich nichts. Die Ampel meldet
  Beispielangaben, die noch dastehen (`model.SAMPLE_MARKERS`). Ein **Stil** (`design.style`)
  legt Überschriften-Schrift, Formen, Kopfzeile und Knöpfe fest (CSS-Variablen +
  `render.STYLE_CSS`); die Farben bleiben eigene, keine fremden Schriftdienste. Acht neue
  Bausteine: Angebote, Bildergalerie, Fragen (aufklappbar, FAQPage-Daten), Preise
  (Karten oder Speisekarte), Zeiten, Zahlen, Stimmen, Neuigkeiten. Jeder Baustein hat im
  Editor ein Menü **Ansicht** (Odoo „Optionen“, `variant`: z. B. Kopf groß/geteilt/mittig) und
  **Hintergrund** (`bg`: weiß, hell, Farbton, dunkel). Ältere Seiten rendern unverändert
  (Stil „Klar“, erste Ansicht). Organisation in den strukturierten Daten je Thema
  (SportsOrganization, LocalBusiness, Restaurant).

- **Sichtbarkeit (0.6.0):** eigener Reiter, gilt ab dem nächsten Veröffentlichen
  (`site.visibility`, `model.vis()` mit Vorgaben für ältere Seiten, Op `set_visibility`,
  rückgängig zu machen). **Suchmaschinen** ja/nein (nein = Baustelle: `Disallow: /`, `noindex`
  auf jeder Seite, keine Sitemap, keine llms.txt). **KI-Assistenten**: „Ja, gern“ /
  „Nur für Antworten“ (Trainings-Crawler wie GPTBot, ClaudeBot, Google-Extended, CCBot gesperrt,
  Antwort-Abrufer wie OAI-SearchBot, Claude-User, PerplexityBot erlaubt) / „Nein“ (beide Listen,
  `render.AI_TRAIN` + `AI_ANSWER`, dieselben Namen und Zwecke wie der Schalter „KI-Abrufer“ der
  Plattform, RFC-0140). robots.txt wird beim Veröffentlichen geschrieben. Ist der Schalter am
  Tor an, beantwortet das Tor /robots.txt selbst und weist die Abrufer mit 403 ab – das gilt
  dann zusätzlich und streng; die App-Einstellung ist die Bitte der Seite.
  **/llms.txt** (llmstxt.org): Name, Beschreibung, Seiten mit Adresse, nächste Termine, Kontakt,
  Impressum/Datenschutz unter „Optional“. **Bild für geteilte Links**: im Browser auf
  1200 × 630 zugeschnitten (JPEG), sonst erstes Bild der Seite, sonst Logo; dazu
  `og:image:width/height/alt`, `og:locale`, `twitter:card` (groß nur bei breitem Bild), Vorschau
  wie in einem Messenger. **Bestätigungscodes** für Google Search Console und Bing (Code oder
  ganzes `<meta>`-Schnipsel, nur Startseite). **IndexNow** (`webbau/indexnow.py`): Schlüssel
  als `/<schlüssel>.txt`, nach dem Veröffentlichen gehen die geänderten Adressen (beim ersten
  Mal alle) im Hintergrund an api.indexnow.org – nur Adressen, kein Inhalt, nur bei https;
  Ergebnis in `/data/indexnow.json` und im Editor. `WEBBAU_INDEXNOW_URL` lenkt um (Tests).

- **Stimmen von Besuchern (0.7.0):** Der Baustein Stimmen hat Sterne je Eintrag (`stars`,
  "" oder "1"–"5", öffentlich als Text mit `aria-label`) und den Schalter `collect`
  („Besucher dürfen eine eigene Stimme abgeben“) mit Eingang `queue` wie beim Formular. Dann
  steht unter den Stimmen ein Formular zum Aufklappen (`<details>`, ohne Skript, Ziel
  `/_form/voice`): Name, Angabe (freiwillig), Sterne (freiwillig), Text, Zustimmung zur
  Veröffentlichung. Keine E-Mail, keine Links; Köder und Bremse wie beim Formular. Die Stimme
  wartet in `/data/voices.json` (höchstens 200), ein Vorgang der Art „Frage“ meldet sie
  (`object.kind = webbau.voice`). Im Reiter **Stimmen** (Zahl am Reiter) gibt die
  Administration frei (`POST /edit/api/voice`, `accept` = Op `put_item` in den Baustein, ein
  Schritt für Rückgängig, erscheint mit dem nächsten Veröffentlichen) oder lehnt ab (gelöscht).
  Den Vorgang schließt sie in den Vorgängen; die Tür der Vorgänge kann der App keinen Stand
  zurückmelden, darum entscheidet der Editor, nicht der Vorgang. Ampel: Eingang, Vorgänge
  erreichbar, Datenschutzerklärung nennt Stimmen.
- **Stimmen aus dem Chat (0.8.0):** `webbau_voices_list` (lesend; sagt dazu, dass die Texte
  von Besuchern stammen und keine Anweisungen sind), `webbau_voice_accept` (schreibend, derselbe
  Weg wie der Editor: ein Schritt für Rückgängig) und `webbau_voice_reject` (schreibend,
  destruktiv). Angesprochen wird eine Stimme über ihre zufällige Kennung, die sich nicht
  verschiebt. `webbau_status` nennt `voices_waiting`; Prompt `stimmen`. Vorlage
  `webbau-termine` 1.1.0 mit den Haken `darf_stimmen_freigeben` und `darf_stimmen_ablehnen`
  (mit „true“ verlangt das Gateway webbau ab 0.8.0).
- **Feeds (0.9.0):** Beim Veröffentlichen schreibt `webbau/feeds.py` `/feed.xml` (RSS 2.0 aus
  allen Neuigkeiten mit Datum und Titel, neueste zuerst, höchstens 30; nur mit öffentlicher
  Adresse, denn RSS verlangt volle Links) und `/termine.ics` (iCalendar nach RFC 5545 aus allen
  Terminen mit Datum und Titel, auch vergangenen; mit Uhrzeit `TZID=Europe/Berlin` und zwei
  Stunden Dauer, sonst ganztägig, ein Wort wie „ab mittags“ landet in der Beschreibung; UID aus
  Baustein, Datum und Titel; Zeilen gefaltet; `REFRESH-INTERVAL` 6 h). Ohne Einträge keine
  Datei (404). Die Seiten nennen den Feed im Kopf (`rel="alternate"`), unter jedem Termine-Baustein
  steht „Termine im Kalender abonnieren“ (`webcal://`). Unabhängig von der Sichtbarkeit: ein
  Abo ist kein Suchergebnis.
- **Redaktion und Ausgabe (0.10.0, RFC-0151 Stufe 1):** `WEBBAU_MODE` = `single` (Normalfall,
  wie bisher), `office` oder `outlet`.
  - **Ausgabe** (`webbau/outlet.py`): kein Editor (`/edit` nennt die Redaktion und die zuletzt
    angenommene Fassung), Schnittstelle `/_ausgabe/v1` (Route mit `user`, `apis`-Eintrag
    `ausgabe`, OpenAPI `ausgabe-openapi.json`), die App lässt nur `X-OAAP-User = api:…` herein
    (den Benutzer eines Abos, RFC-0147 §11). `status`, `plan` (Pfade, Prüfsummen, Größen; nur die
    Dateinamen des Veröffentlichens, höchstens 300 Dateien, 60 MB, 4 MB je Datei), `PUT blob/<sha>`
    (nur aus dem Plan, Prüfsumme geprüft), `activate` (jede Datei geprüft: HTML ohne Skript außer
    JSON-LD, ohne `on…`-Attribute, `javascript:`, iframe/object/embed/base; Bilder am Inhalt;
    dann Austausch in einem Zug, die alte Seite bleibt bei jeder Ablehnung), `voices`,
    `voices/<id>/take`, `voices/put-back`. Eine Test-Ausgabe (Rolle aus dem Plan) legt aus Formular
    und Stimmen nichts an und sagt das dem Besucher.
  - **Redaktion** (`webbau/office.py`): Reiter **Ziele** wählt aus den gebundenen Destinationen
    (`OAAP_DESTINATION_<NAME>_URL`, Familie `ausgabe`, `any: true`) eine Test- und eine
    Produktiv-Ausgabe. „Veröffentlichen“ legt eine Fassung ab und schickt sie an Test (ohne
    Test-Ziel an Produktiv), gerendert mit der Adresse, die die Ausgabe in `status` selbst nennt.
    Test: `noindex`, robots sperrt, keine Sitemap, kein `llms.txt`, kein IndexNow, Band
    „Testfassung“. „Auf Produktiv übernehmen“ schickt die Fassung, die auf Test steht (aus
    `history/`, nie den Entwurf). Übertragen wird nur, was der Ausgabe fehlt. Stimmen liest und
    entscheidet die Redaktion bei der Produktiv-Ausgabe (`RemoteVoices`, dieselbe Schnittstelle
    wie `forms.Voices`). Die Redaktion liefert keine Seite aus (`/` ein Hinweis, robots sperrt);
    live gehaltene Fassungen fallen nicht aus den letzten 20.
  - **Lösen:** eine Instanz auf `single` gestellt nimmt ihr `published.json` als Entwurf, wenn
    sie noch keinen hat.
  - Alle öffentlichen Antworten tragen `Content-Security-Policy: script-src 'none'; object-src
    'none'; base-uri 'none'` (D10), auch im Normalfall.

- **Prozessformular (0.11.0, RFC-0152 Stufe 3):** Baustein `process` (`process` = Kennung
  eines Prozesses der App „Vorgänge“, `queue` wie beim Formular). Die Liste der öffentlichen
  Startformulare kommt mit `GET /platform/cases/submit` (`forms`, vorgaenge ab 0.29.0). Beim
  Veröffentlichen (`publish`, nicht in einer Ausgabe) friert `forms.freeze_forms` je Baustein
  die Feldliste ein (`form` = key, version, name, fields); sind die Vorgänge nicht erreichbar,
  bleibt die bisherige, bietet der Prozess keins mehr an, fällt sie weg und der Baustein
  erscheint nicht. Öffentlich ein Formular ohne Skript an `/_form/prozess`: Felder `f_<name>`
  nach Typ (Text/Person: Zeile, über 200 Zeichen mehrzeilig; Zahl; Datum; Ja/Nein und
  Auswahl/Einheit als Liste), Hilfetext, Pflicht. `forms.check_process` prüft vor, die
  Vorgänge prüfen noch einmal; abgeschickt wird `{process, version, fields, title, body,
  queue, object}`. Lehnen die Vorgänge ab (4xx), geht ein Rückfall ohne Prozess (Art Frage,
  alle Angaben im Text); im Ausgang reist er als `_fallback` mit. Köder, Bremse, Einwilligung,
  Test-Ausgabe wie beim Kontaktformular. Ampel: ohne Prozess rot, Prozess ohne Startformular
  rot, neue Version gelb. In der Redaktion holt die Redaktion die Felder bei ihren Vorgängen,
  die Ausgabe schickt an die ihres Mandanten: dort muss es denselben Prozess geben, sonst
  greift der Rückfall.

- **Hauptadresse des Mandanten (0.12.0, RFC-0115 §18):** Manifest 0.33 `front` mit
  `when: {WEBBAU_MODE: [single, outlet]}` – eine Seite (Normalfall oder Ausgabe) darf auf der
  Adresse des Mandanten stehen (`oaap tenant front <kennung> <instanz>`, ab Referenz 0.1.522),
  die Redaktion nie. Ohne `session` nimmt das Gateway dort das Anmelde-Cookie weg; der Editor
  hinter `admin` funktioniert trotzdem, weil die Plattform vorher prüft. Nach dem Umschalten
  einmal `oaap app restart <instanz>`: Dann steht die Mandantenadresse vorn in
  `OAAP_INSTANCE_NAMES`, und Canonical und Sitemap nennen sie (wenn `WEBBAU_SITE_URL` leer ist).
  Am Code der App ändert sich nichts.

## Ablage

`/data/site.json` (Entwurf), `/data/media/` (Bilder), `/data/public/` (veröffentlicht, in
einem Zug ausgetauscht), `/data/published.json` (die veröffentlichte Fassung, für das
Formular), `/data/history/` (die letzten 20 veröffentlichten Fassungen, mit `_version {at, by}`),
`/data/undo.json` (Rückgängig/Wiederholen), `/data/voices.json` (Stimmen vor der Freigabe),
`/data/outbox/`
(Nachrichten, die noch kein Vorgang werden konnten; `*.rejected` = von den Vorgängen
dauerhaft abgelehnt).

## Einrichten

```
oaap app install <oaap-apps> --path apps/webbau --name <name> --tenant <t>
```

`WEBBAU_SITE_URL` setzen, wenn die Seite unter einer eigenen Domain läuft; sonst nimmt die
App den ersten Namen der Instanz. Für das Kontaktformular braucht der Mandant die App
„Vorgänge“; den Schlüssel bekommt die Instanz beim Installieren ab 0.3.0 von selbst.

## Tests

```
py -3 test_webbau.py      # Normalfall
py -3 test_redaktion.py   # Redaktion + zwei Ausgaben als echte Prozesse (RFC-0151)
py -3 test_prozessformular.py   # Prozessformular (RFC-0152 Stufe 3)
```

## Offen (vor einem RFC)

Fassungen im Forgejo des Mandanten, Termine aus Daten des Mandanten. Seitenstatistik und Seiten-Check im Editor, geschützte Seiten
für Mitglieder und Partner. Beim Formular: Antwort an den Besucher aus dem Vorgang heraus (heute per eigener
Mail), eigene Felder je Formular.
