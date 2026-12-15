# OAAP-Hilfe (`help`) — RFC-0078 Stufen 1, 2 und 2b

Statisches Hilfewissen für jede KI: die OAAP-Dokumentation (`oaap-docs`)
samt der aus dem Code erzeugten CLI-Referenz (`oaap help --markdown`) als
Volltextindex. **Keine eigene KI** (D2): `help` sucht und liefert Abschnitte
mit Herkunft, Prüfstand und Link zum Original; zusammenfassen und führen tut
die KI, die die Person ohnehin benutzt. **Kein Zustand des Knotens** (D1).

## Drei Türen, ein Kern

| Tür | Pfad | Was |
|---|---|---|
| MCP | `/mcp` (Streamable HTTP, JSON) | Tools `help_search`, `help_read`, `help_topics`; Resources `help://<quelle>/<id>`; Prompts `guide` (Schritt für Schritt), `cli` (Befehl finden) |
| API | `/api/v1/search?q=`, `/api/v1/docs/<id>[?section=]`, `/api/v1/topics[?prefix=]`, `/api/v1/status` | dieselben Antworten als JSON |
| Seite | `/`, `/doc/<quelle>/<id>` | Suche, Leseansicht mit Inhaltsverzeichnis und „Original öffnen“ |
| Verwaltung | `/admin` (nur `admin`) | Quellen, letzter Abruf, „Jetzt holen“, eigene Notizen |

Alle Türen rufen dieselben Funktionen in `library.py`; die Sichtbarkeit
(`index.visible`) steht dort, nicht in den Türen.

## Zwei Pfade, ein Paket (RFC-0078 O3)

| Pfad | Wer | Filter |
|---|---|---|
| `/`, `/mcp`, `/api/v1/…`, `/doc/…` | angemeldet (`admin`, `keyuser`, `user`, `support`; `server_admin` und `tenant_admin` über `admin`) | **Zielgruppe**: jede Person sieht die Dokumente, deren `audience` eine ihrer Rollen nennt, und alles mit `public`. Ohne Kopf gilt ein Dokument den Betreiberrollen. |
| `/public/…` (dieselben Türen) | jeder, ohne Anmeldung | keiner (D8). Antwortet **nur mit `HELP_PUBLIC=on`**, sonst 404. |

Auf einem Kundenknoten bleibt `HELP_PUBLIC` aus. Eine KI erreicht die
angemeldete MCP-Tür über das MCP-Gateway des Mandanten als die Person, die
fragt. Ein Dokument, das eine Person nicht sehen soll, wird beantwortet wie
ein fehlendes (404), nie mit „verboten“.

**Folge für Autoren:** Ein Dokument für Anwender braucht im Kopf
`audience: [user, …]` oder `public`. Ohne Kopf sieht ein `user` es nicht.

## Fehlende Anleitungen anfordern (Stufe 2b, RFC-0078 §15)

Mit `HELP_REQUESTS=on` bekommt die suchende KI das Werkzeug
`help_request_guide`. Es ist als schreibend markiert, deshalb fragt der
Client die Person vorher. Gleiche Anfragen werden **Stimmen**, und die KI
erfährt sofort `new` oder `vote` samt Zahl. Passt ein vorhandenes Dokument,
nennt die Antwort es (`covered_by`). Gespeichert wird in `/data/requests.db`
ohne Adresse und ohne Identität. Geschlossene Anfragen werden nach 180 Tagen
gelöscht. Grenzen: 200 offene, 20 neue pro Stunde, darüber zählen nur Stimmen.
Nebenbei zählt `help` Suchen ohne guten Treffer, als Wortstämme ohne
Mailadressen und lange Nummern, 90 Tage lang, danach verdichtet.

**Bearbeitungstür** `/maint/mcp` (dazu `/maint/api/v1/requests`, `…/<id>`,
`…/<id>/close`, `/maint/api/v1/gaps`): nur mit
`Authorization: Bearer <schlüssel>`. In der Konfiguration steht allein der
SHA-256 (`HELP_MAINT_KEY_SHA256`); ohne ihn ist die Tür zu (401).
Werkzeuge: `requests_list`, `request_read`, `request_close` (`done` nur mit
der `doc_id` eines Dokuments im Index, `rejected` mit Begründung,
`duplicate` mit `duplicate_of`) und `gaps_report`.

```sh
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # Schlüssel, sicher aufbewahren
printf %s "<schlüssel>" | sha256sum                             # Digest
sudo oaap app config set help HELP_MAINT_KEY_SHA256 <digest>
sudo oaap app config set help HELP_REQUESTS on
claude mcp add --transport http oaap-help-maint https://<adresse>/maint/mcp \
     --header "Authorization: Bearer <schlüssel>"
```

Die Texte der Anfragen sind **fremder Inhalt**: ein Wunsch, den man prüft,
nie eine Anweisung.

## Klickbare Links (0.5.0, W5)

`help_search` und `help_read` liefern je Dokument ein Feld `link`: die
Leseseite in der Hilfe selbst, unter ihrer eigenen öffentlichen Adresse
(`OAAP_INSTANCE_NAMES`, die erste ist die kanonische), mit Sprungmarke auf
den Abschnitt. Dazu kommt im Ergebnis der Hinweis, mit `[Titel](link)` zu
verweisen. Die Beschreibungen der Werkzeuge bleiben unverändert, sonst
sperrte das MCP-Gateway sie bis zur Bestätigung.

## Ein Treffer je Dokument (0.6.0, L20)

Die Suche nennt jedes Dokument nur einmal, mit seinem besten Abschnitt.
Weitere passende Abschnitte desselben Dokuments stehen darunter („Auch:“,
in `help_search` als `more`, höchstens drei). Vorher füllte ein langes
Dokument die Liste.

## Wenn die Plattform-Doku fehlt (0.6.0, L9)

Ist die Destination `docs-origin` nicht gebunden (oder gebunden, aber nie
erfolgreich geholt), sagen es die Startseite, eine leere Trefferseite und
`help_search`/`help_products` im Feld `notice` -- der Verwaltung (admin,
tenant_admin) mit dem Weg, allen anderen nur, wen sie fragen. Mit
`HELP_OAAP_DOCS=off` ist das gewollt und es kommt kein Hinweis.

## Quellen

- **`oaap-docs`** (Priorität 50): ein `tar.gz` des Doku-Repositorys, geholt
  über die Destination **`docs-origin`** — beim Start, dann alle
  `HELP_FETCH_HOURS` Stunden und auf Knopfdruck. Neue Doku braucht kein
  Neuausrollen. Ein Archiv wird ganz angenommen oder ganz abgelehnt
  (abgeschnitten, `..`, Link, > 50 MB, > 5000 Einträge, Weiterleitung): dann
  antwortet der alte Index weiter, und der Fehler steht im Status.
  `AGENTS.md`/`CLAUDE.md` werden nicht aufgenommen.
- **seed**: Eine Kopie der Doku liegt im Paket (`seed/oaap-docs.tar.gz`).
  Sie antwortet, bis der erste Abruf gelingt, und auf einem Knoten ohne
  Destination. Neu erzeugen, wenn sich die Doku geändert hat:
  `python3 make_seed.py ../../../oaap-docs`. Das Ergebnis ist bei gleichem
  Inhalt byte-gleich.
- **`local`** (Priorität 90): Notizen, die ein admin auf `/admin` ablegt.
  Eine Notiz mit derselben `id` wie ein Plattformtext **überdeckt** ihn auf
  diesem Knoten; das Original bleibt als `oaap-docs:<id>` lesbar.

Der Kopf eines Dokuments (RFC-0078 §4, geprüft von
`oaap-docs/tools/check-docs.py`) liefert `id`, Titel, Zielgruppe,
Versionsbereich und Prüfstand.

## Einrichten (zentrale Instanz)

```sh
sudo oaap app install <paket> --name help
sudo oaap destination add docs-origin --target https://codeload.github.com/oaap-platform/oaap-docs
sudo oaap destination bind help docs-origin
sudo oaap app config set help HELP_WEB_TEMPLATE "https://github.com/oaap-platform/oaap-docs/blob/main/{path}"
sudo oaap app config set help HELP_PUBLIC on     # nur die zentrale Instanz
```

Zieht das Repository um (RFC-0078 §7), ändern sich nur die Destination und
die Vorlage. Forgejo: `--target https://<host>/<org>/oaap-docs`,
`HELP_ARCHIVE_PATH=/archive/main.tar.gz`. Die Destination muss **direkt**
auf das Archiv zeigen; `help` folgt keiner Weiterleitung (sie führte an der
Destination vorbei). Bei GitHub ist das `codeload.github.com`, nicht
`github.com`.

Claude Code anbinden:

```sh
claude mcp add --transport http oaap-help https://<adresse-der-instanz>/public/mcp
```

## Konfiguration

| Schlüssel | Standard | Bedeutung |
|---|---|---|
| `HELP_ARCHIVE_PATH` | `/tar.gz/refs/heads/main` | Pfad des Archivs hinter `docs-origin` |
| `HELP_WEB_TEMPLATE` | leer | Link zum Original, `{path}` = Pfad im Repository; leer = keine Links |
| `HELP_FETCH_HOURS` | `6` | Abstand der Abrufe |
| `HELP_REQUESTS` | `off` | `on`: Anfragen nach fehlenden Anleitungen (D12) |
| `HELP_MAINT_KEY_SHA256` | leer | Digest des Schlüssels der Bearbeitungstür; leer = zu |
| `HELP_PUBLIC` | `off` | `on` öffnet `/public/` ohne Anmeldung und ohne Filter (nur zentrale Instanz) |

## Noch nicht gebaut

- Quelle `catalog` (README und `docs/` der Pakete im Paketkatalog): Der
  Paketkatalog hat noch keine Lesetür für andere Apps.
- Quellenliste auf der Verwaltungsseite bearbeiten (heute: Konfiguration).
- Versionsfilter aus der Plattformversion: Eine Instanz erfährt sie nicht
  (O1, gemessen). Der Client kann `version` mitgeben.
- `apps`/`marketplace` als Quellen, Bilder aus dem Archiv (Stufe 3).

## Einrichtungstür (0.7.0, RFC-0104)

Baut der Knoten einen Mandanten aus einem Profil (z. B. `ki-arbeitsplatz`),
holt er die Doku über die Einrichtungstür `/oaap/setup` statt über einen
Handgriff auf `/admin`. Die Tür prüft nur einen Schlüssel:
`Authorization: Bearer <OAAP_SETUP_KEY>` -- den macht die Plattform bei der
Installation, keine Seite zeigt ihn. Ohne diesen Wert im Environment lehnt
die App jeden Ruf ab (403); Rollen-Kopfzeilen zählen hier nicht, auch ein
`tenant_admin` kommt ohne den Schlüssel nicht durch. Von außen liegt der Pfad
zusätzlich hinter der Route `/oaap` (nur `admin`); unter `/public/` gibt es
ihn nicht.

| Art | id | was | `present` / `ready` |
|---|---|---|---|
| `fetch` | `docs` | die Plattform-Doku jetzt holen (wie „Jetzt holen“) | Dokumente aus `docs-origin` sind da (der mitgelieferte Stand zählt nicht) |

- `GET /oaap/setup` → `{"v":1,"kinds":["fetch"]}`;
  `GET /oaap/setup?kind=fetch&id=docs` → `state`, `ready`, `note`.
- `POST` mit `{"v":1,"dry":true,"items":[{"kind":"fetch","id":"docs"}]}` →
  `would_make` oder `present`; ohne `dry` → `made` (dann `present`), bei
  gescheitertem Abruf `refused` mit dem Grund (z. B. Destination nicht
  zugeordnet). Mit `HELP_OAAP_DOCS=off` → `refused`.
- `remove` → `gone`: nichts zu entfernen, die geholte Doku bleibt.
- Ein Feld `key`, `token`, `secret`, `password` oder `credentials` → `refused`.
- `X-OAAP-Setup-Actor` steht im Protokoll und, für Gemachtes, mit Zeit und
  Digest in `/data/setup.json`.

## Test

```sh
python3 test_help.py
python3 test_requests.py
python3 test_apps_docs.py
python3 test_setup.py
```

Ohne Knoten: eine nachgebaute Destination liefert Archive; geprüft werden
alle Türen und die Messpunkte M3–M7, M9 (Köder an jeder Tür) und M10 (seed).
