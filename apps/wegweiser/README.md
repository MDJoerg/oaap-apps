# Wegweiser — Kurzlinks, Zählpixel, Einmal-Übergaben

Eine Adresse der Form `https://go.example.org/<area>/<key>` wird
öffentlich aufgelöst. Die **Area** sagt, was passiert, und trägt
Voreinstellungen und Verantwortung; der **Key** ist alphanumerisch,
höchstens 8 Zeichen, Groß-/Kleinschreibung egal.

| Typ der Area | Beim Aufruf |
|---|---|
| `redirect` | 302 auf die Ziel-URL (mit PIN: Zwischenseite, dann 302) |
| `pixel` | 1×1-GIF, `no-store`; zählt „geladen", nicht „geöffnet" |
| `download_once` | Zwischenseite; erst der Knopf lädt, danach ist der Key tot |
| `download_window` | wie oben, von/bis und optional Höchstzahl an Abrufen |
| `upload_once` | Formular; genau eine Datei per PUT, danach ist der Key tot |

Einmal-Links entwertet **nie der erste GET**: Mailprogramme und
Messenger rufen Links beim Empfang für Vorschauen auf. Erst der POST
von der Zwischenseite lädt herunter, erst der PUT lädt hoch. Zwei
gleichzeitige Klicks liefern einen Einmal-Download genau einmal
(atomarer Zähler in SQLite).

## Rollen

Die Plattform kennt die Rollen fest, die App erfindet keine eigenen.

- **admin** legt Areas an, setzt Eigenschaften und trägt je Area
  Verantwortliche ein (Benutzernamen; sie brauchen die Rolle `keyuser`).
- **keyuser** verwaltet die Areas, für die er eingetragen ist: alle
  Links darin sehen, ändern, löschen, Wunsch-Keys vergeben, Statistik.
  In anderen Areas ist er ein normaler Benutzer.
- **user** legt Links in offenen Areas an und sieht nur eigene.

Links gehören an die Benutzer-UUID (`X-OAAP-User-Id`, RFC-0040).
Verantwortliche werden per Benutzername benannt, weil ein Admin keine
UUIDs kennt und die Plattform Apps kein Benutzerverzeichnis bietet.

## Routen im Manifest

| Pfad | Rolle | Inhalt |
|---|---|---|
| `/admin` | admin | Areas |
| `/manage` | user | eigene Links, Link-Seite mit Statistik, Areas (Keyuser) |
| `/api` | user | REST-API, gleiche Rechte wie die Oberfläche |
| `/` | public | `/<area>/<key>`, Zwischenseiten, sonst 404 |

**Einstieg aus dem Portal (0.8.3, Manifest 0.25 `open`):** Kachel und
Instanzliste öffnen für Verwalter `/admin`, für alle anderen `/manage`.
Vorher führten sie auf `/`, die Weiterleitung für die Welt, die ohne
Kurzlink nichts zeigt.

**Etikett, gültig ab, Seite davor/danach (0.10.0, Vertrag 0.3, RFC-0144 §19):**
Links tragen ein eigenes Etikett `ref` (eindeutig je App bzw. Person,
`409 ref_taken`), `GET/PUT/DELETE /api/v1/links/ref/{ref}` (PUT = anlegen oder
ändern), `?ref=` in der Liste. Weiterleitungen kennen `valid_from` und
`fallback_url`: vor Beginn und nach Ablauf `302` dorthin statt `404`.

**Rücklauf (0.9.0, Vertrag `oaap.work.shortlinks` 0.2, RFC-0144 §17):** Die
Plattform nennt über `PUT /api/v1/follow` die Hosts des Mandanten. Links der
Plattform-Area mit Kampagne, die per https auf einen davon führen, bekommen
beim Weiterleiten `utm_campaign` (Kurzname der Kampagne) und `utm_source`
(Kanal) angehängt. Fremde Ziele bleiben unverändert.

Auf `/` setzt das Gateway keine Identitäts-Kopfzeilen und bremst je
Client-Adresse (RFC-0010). PIN-Sperre, Fristen und Zähler führt die App:
fünf falsche PINs sperren den Link 15 Minuten, jede weitere Sperre
verdoppelt sich. Gezählt wird je Link, nicht je Adresse.

Reservierte Area-Slugs: `admin`, `api`, `auth`, `healthz`, `manage`,
`platform`, `static`.

## Statistik und Speichertiefe

Die Speichertiefe ist eine Eigenschaft der Area (`log_level`):

| Stufe | je Zugriff gespeichert |
|---|---|
| `count` | nur der Zähler am Link |
| `minimal` | Zeitpunkt, Ergebnis |
| `standard` | dazu IP gekürzt (v4 /24, v6 /48), Referer-Host, Geräteklasse, Browser- und OS-Familie, erste Sprache |
| `full` | dazu volle IP, voller User-Agent, voller Referer, volle `Accept-Language` |

`log_retention_days` je Area (Vorgabe 90). Ein stündlicher Lauf in der
App löscht ältere Zeilen und die Bytes verfallener oder verbrauchter
Dateien; der Link-Eintrag bleibt mit Namen und Zahlen.

**Aufrufe sind Menschen (0.8.2):** Automaten und Link-Vorschauen
(Geräteklasse `bot`, etwa die Vorschau eines Messengers) zählen nicht als
Aufrufe oder Besucher — weder in `GET stats?day=` noch bei den Kampagnen.
`stats?day=` nennt sie als `bots`; die Geräte-Übersicht zeigt sie weiter,
und „Zugriffe gesamt“ zählt jeden Zugriff.

Ergebnisse: `redirected`, `pixel`, `landing`, `downloaded`, `uploaded`,
`pin_wrong`, `pin_locked`, `expired`, `exhausted`, `disabled`,
`not_found`.

## REST-API

Basis `/api/v1`, JSON. Anmeldung wie jede angemeldete Route: Sitzung im
Browser oder ein API-Schlüssel der Plattform
(`Authorization: Bearer oaapk_…`, RFC-0027). Fehler kommen als
`{"error": {"message": "…", "code": "…"}}` mit 401/403/404/405/409/
410/411/413/415/422.

| Methode und Pfad | Wer | Was |
|---|---|---|
| `GET /me` | alle | Identität, Rollen, nutzbare Areas |
| `GET /areas` | alle | Areas (Admin: alle mit allen Feldern; sonst nutzbare, ohne Verwaltungsfelder) |
| `POST /areas` | admin | Area anlegen: `slug`, `type`, dazu optional alle Felder unten |
| `GET /areas/{slug}` | Nutzer der Area | eine Area |
| `PATCH /areas/{slug}` | admin | Felder ändern (Typ nicht) |
| `DELETE /areas/{slug}` | admin | Area mit allen Links, Dateien, Zugriffen |
| `GET /areas/{slug}/stats?days=30` | Verantwortliche | Auswertung der Area |
| `GET /areas/{slug}/accesses?limit&offset&format=csv` | Verantwortliche | Zugriffszeilen |
| `GET /links?area=&all=1` | alle | eigene Links; Verantwortliche mit `area=` alle der Area; Admin mit `all=1` alle |
| `POST /links` | Nutzer der Area | Link anlegen (Felder unten) |
| `GET /links/{id}` | Besitzer, Verantwortliche | ein Link |
| `PATCH /links/{id}` | Besitzer, Verantwortliche | `title`, `note`, `disabled`, `expires_at`, `target_url`, `valid_from`, `valid_until`, `max_downloads`, `fallback_url`, `ref`, `pin` (leer = entfernen) |
| `GET/PUT/DELETE /links/ref/{ref}` | Anlegende | über das eigene Etikett lesen, anlegen oder ändern (PUT), löschen (0.10) |
| `DELETE /links/{id}` | Besitzer, Verantwortliche | Link löschen (Datei geht mit) |
| `PUT /links/{id}/file` | Besitzer, Verantwortliche | Datei an Download-Link hängen: roher Body, Kopfzeile `X-File-Name` (URL-kodiert), `Content-Type` |
| `GET /links/{id}/file` | Besitzer, Verantwortliche | Datei holen (auch die eines eingegangenen Uploads) |
| `DELETE /links/{id}/file` | Besitzer, Verantwortliche | Datei entfernen; ein Upload-Link wartet danach wieder |
| `GET /links/{id}/qr?format=png&scale=8&host=&download=1` | Besitzer, Verantwortliche | QR-Code der öffentlichen Adresse als PNG oder SVG (`format`), `scale` Pixel je Modul (2–32), `host` eine der eingetragenen Adressen (Vorgabe: die erste), `download=1` als Datei `<area>-<key>.png` |
| `GET /hosts` | alle | öffentliche Adressen: `hosts` (alle, Vorgabe zuerst), `platform` (von der Plattform), `extra` (ergänzt), `default`, `configured` |
| `PUT /hosts` | admin | ergänzte Adressen und Vorgabe setzen: `{"hosts": ["go.example.org", …], "default": "https://go.example.org"}`; `default` leer = erste der Liste |
| `GET /links/{id}/stats?days=30` | Besitzer, Verantwortliche | Auswertung |
| `GET /links/{id}/accesses?limit&offset&format=csv` | Besitzer, Verantwortliche | Zugriffszeilen |
| `GET /campaigns?archived=0&days=30` | alle | Kampagnen als Baum mit Summen über den Teilbaum |
| `POST /campaigns` | alle | Kampagne anlegen: `title`, `key` (leer = aus dem Titel), `parent` (Id oder Kurzname), `starts_on`, `ends_on`, `description` |
| `GET /campaigns/{id oder key}` | alle | Kampagne, Summen, eigene Links |
| `PATCH /campaigns/{id oder key}` | Ersteller, admin | Felder ändern, `archived`; der Kurzname bleibt fest |
| `DELETE /campaigns/{id oder key}` | Ersteller, admin | nur leere Kampagnen (sonst 409: archivieren) |
| `GET /campaigns/{id oder key}/stats?days=30` | alle | Aufrufe je Tag, Kanal, Unterkampagne; je Link nur die eigenen |

Area-Felder: `title`, `description`, `responsible` (Liste von
Benutzernamen), `open_for_users`, `active`, `key_length` (4–8),
`custom_keys`, `default_ttl_days`, `max_ttl_days` (gilt für Benutzer,
nicht für Verantwortliche; 0 = unbegrenzt), `pin_required`,
`pin_min_length`, `max_file_mb`, `allowed_extensions` (`pdf,zip`),
`log_level`, `log_retention_days`.

Link-Felder beim Anlegen: `area` (Pflicht), `key` (nur Verantwortliche,
wenn die Area Wunsch-Keys erlaubt), `title`, `note`, `pin`,
`expires_at`, `target_url` (redirect), `valid_from` (redirect und Downloads), `fallback_url` (redirect), `ref`, `valid_until`,
`max_downloads` (download_window), `campaign` (Id oder Kurzname), `channel`
(`web`, `social`, `print`, `mail`, `chat`, `other`). Zeiten als ISO mit `Z`
(`2030-06-01T12:00:00Z`) oder ohne Zone in der Zeitzone der Instanz
(`WEGWEISER_TZ`, Vorgabe Europe/Berlin). Die Antwort enthält `url`
(unter der ersten eingetragenen Adresse, sonst dem Host der Anfrage),
`urls` (unter jeder eingetragenen Adresse), `has_pin`, `file_present`,
`hit_count`, `download_count`, `state` (Upload: `waiting`/`received`).

Öffentliche Endpunkte je Link, ohne Anmeldung:

- `GET /<area>/<key>` — je nach Typ 302, GIF, Zwischenseite, Formular
- `POST /<area>/<key>` mit Formular `pin=…` — Weiterleitung mit PIN
  oder Download
- `PUT /<area>/<key>` mit rohem Body, `X-File-Name`, optional `X-Pin` —
  der eine Upload; Antwort 201 mit `sha256`
- Beim Zählpixel darf `.gif` oder `.png` angehängt werden

## Beispiel

```sh
# Area anlegen (admin)
curl -X POST https://go.example.org/api/v1/areas \
  -H "Authorization: Bearer oaapk_…" -H "Content-Type: application/json" \
  -d '{"slug":"r","type":"redirect","title":"Kurzlinks","responsible":["kai"]}'

# Link anlegen
curl -X POST https://go.example.org/api/v1/links \
  -H "Authorization: Bearer oaapk_…" -H "Content-Type: application/json" \
  -d '{"area":"r","target_url":"https://example.org/lang/und/breit","title":"Einladung"}'

# Datei an einen Download-Link hängen
curl -X PUT https://go.example.org/api/v1/links/<id>/file \
  -H "Authorization: Bearer oaapk_…" -H "X-File-Name: vertrag.pdf" \
  -H "Content-Type: application/pdf" --data-binary @vertrag.pdf
```

## Kampagnen (0.7)

Kampagnen bündeln Links (RFC-0144 §10): ein Baum mit höchstens vier Ebenen,
Kurzname in der Instanz eindeutig und fest, Zeitraum optional. Ein Link
gehört zu höchstens einer Kampagne und trägt einen Kanal. Gezählt wird je
Kampagne über ihren Teilbaum: Aufrufe mit erfülltem Zweck (`redirected`,
`pixel`, `landing`, `downloaded`, `uploaded`) je Tag, Kanal, Unterkampagne.
Alle sehen alle Kampagnen und dürfen ihre Links zuordnen; ändern darf, wer
sie angelegt hat, und `admin`. Titel und Ziel fremder Links bleiben
verborgen, ihre Klicks zählen mit. Die Spalten `campaign_id`/`channel`
ergänzt die App beim Start in einer alten Datenbank.

## Konfiguration

| Variable | Vorgabe | Bedeutung |
|---|---|---|
| `WEGWEISER_MAX_UPLOAD_MB` | 512 | Obergrenze je Datei; Areas dürfen weniger, nie mehr |
| `WEGWEISER_TZ` | Europe/Berlin | Zeitzone für Eingaben und Anzeige |
| `OAAP_APP_SECRET` | von der Plattform | Salz der PIN-Hashes |

Daten liegen unter `/data`: `wegweiser.db` (SQLite, WAL) und
`files/<area>/<link-id>/content`.

## Tests

```sh
python3 test_wegweiser.py
```

Startet den Dienst im Prozess und prüft Areas, alle fünf Typen, PIN und
Sperre, gleichzeitige Klicks auf einen Einmal-Download, Speichertiefen,
Formulare und den Aufräumlauf. Keine Fremdbibliothek.

## Öffentliche Adressen

Eine Instanz trägt auf der Plattform einen Hauptnamen und beliebig
viele Aliasse (RFC-0018), etwa `go.example.org` und `go.example.net`;
alle führen zur selben Instanz. Seit OAAP 0.1.126 gibt die Plattform
diese Namen der App mit (RFC-0043): `OAAP_INSTANCE_NAMES`, Hauptname
zuerst, dann Aliasse, dann die Knoten-Adresse, jeder als Ursprung mit
Schema. Die App liest die Variable beim Start und zeigt die Namen unter
„Öffentliche Adressen" zum Lesen. Die Verwaltung kann Adressen ergänzen
(eine je Zeile, ohne Schema gilt https; `localhost` und `127.*`
bekommen http) und die Vorgabe wählen; ohne Wahl ist es der erste
Plattform-Name. Die Vorgabe steht in `url`, in der Link-Liste und im
QR-Code; jede andere Adresse ist auf der Link-Seite wählbar und für den
QR-Code per `host=` abrufbar. Gibt es weder Plattform-Namen noch
ergänzte, gilt der Host der Anfrage. Auf einer Plattform vor 0.1.126
fehlt die Variable, und die ergänzten Adressen sind die ganze Liste.

Die Adressen sind kein Zugriffsschutz: die Plattform entscheidet, welche
Namen die Instanz erreichen. Ein unbekannter `host` in der API ist ein
422, auf der Link-Seite gilt dann die Vorgabe. Ändern sich die Namen
auf der Plattform, erzeugt sie den Container neu; die App braucht dafür
nichts zu tun.

## QR-Code

Jede Link-Seite zeigt den QR-Code der öffentlichen Adresse und bietet
ihn als PNG und SVG zum Herunterladen an; die API liefert ihn unter
`/links/{id}/qr`. Der Encoder steckt in `qr.py` (Byte-Modus,
Fehlerkorrektur M, Versionen 1–10, also bis 213 Byte) und braucht
keine Fremdbibliothek. Zählpixel bekommen keinen QR-Code.

## Nicht in 0.4

E-Mail bei Upload-Eingang, Geo-Auswertung, Mehrfach-Upload, eigene
Domains je Area, Rechte an Links weitergeben.
