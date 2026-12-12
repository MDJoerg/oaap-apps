# REST-API

Alles, was die Oberfläche kann, geht auch per Programm – mit denselben Rechten.

- Basis: `https://<adresse>/api/v1`, JSON.
- Anmeldung: die Sitzung im Browser oder ein API-Schlüssel der Plattform
  (`Authorization: Bearer oaapk_…`, im Portal unter „Zugänge“).
- Fehler: `{"error": {"message": "…", "code": "…"}}`.

| Methode und Pfad | Wer | Was |
| --- | --- | --- |
| `GET /me` | alle | Identität und nutzbare Areas |
| `GET /areas` | alle | Areas |
| `POST /areas` | admin | Area anlegen |
| `PATCH /areas/{slug}` | admin | Area ändern (Typ nicht) |
| `DELETE /areas/{slug}` | admin | Area mit allem löschen |
| `GET /areas/{slug}/stats`, `/accesses` | Verantwortliche | Auswertung, Zugriffe (`format=csv`) |
| `GET /links?area=` | alle | eigene Links; Verantwortliche mit `area=` alle der Area |
| `POST /links` | Nutzer der Area | Link anlegen |
| `GET`/`PATCH`/`DELETE /links/{id}` | Besitzer, Verantwortliche | lesen, ändern (nur die gesendeten Felder, seit 0.8.1 auch Titel und Notiz), löschen |
| `PUT`/`GET`/`DELETE /links/{id}/file` | Besitzer, Verantwortliche | Datei anhängen, holen, entfernen |
| `GET /links/{id}/qr?format=png\|svg` | Besitzer, Verantwortliche | QR-Code |
| `GET /links/{id}/stats`, `/accesses` | Besitzer, Verantwortliche | Auswertung, Zugriffe |
| `GET`/`PUT /hosts` | alle / admin | öffentliche Adressen |
| `GET /campaigns` | alle | alle Kampagnen als Baum (`path`, `depth`, `children`) mit Summen über den Teilbaum (`totals`); `archived=0` blendet archivierte aus |
| `POST /campaigns` | alle | Kampagne anlegen: `title`, `key?`, `parent?` (Id oder Kurzname), `starts_on?`, `ends_on?`, `description?` |
| `GET /campaigns/{id\|key}` | alle | Kampagne mit Summen und den eigenen Links |
| `PATCH`/`DELETE /campaigns/{id\|key}` | Ersteller, admin | ändern, archivieren (`archived`), löschen (nur leer) |
| `GET /campaigns/{id\|key}/stats?days=` | alle | Aufrufe je Tag, je Kanal (`by_channel`), je Unterkampagne (`by_child`), je eigenem Link |

Links tragen `campaign` (Id oder Kurzname; leer = keine) und `channel`
(`web`, `social`, `print`, `mail`, `chat`, `other` oder leer); die Antwort
nennt die Kampagne mit Pfad.

## Beispiel

```sh
curl -X POST https://go.example.org/api/v1/links \
  -H "Authorization: Bearer oaapk_…" -H "Content-Type: application/json" \
  -d '{"area":"r","target_url":"https://example.org/lang/und/breit","title":"Einladung"}'
```

Zeiten als ISO mit `Z` (`2030-06-01T12:00:00Z`) oder ohne Zone in der Zeitzone
der Instanz (Vorgabe Europe/Berlin).

## Kurzlinkdienst des Mandanten (ab 0.8)

Benennt die Mandantenverwaltung diese Instanz als Kurzlinkdienst
(`oaap tenant shortlinks <mandant> <instanz>`), legen andere Apps des Mandanten
Links über die Plattform an – ohne eigenen Schlüssel beim Wegweiser. Dafür gibt
es den Vertrag `oaap.work.shortlinks`:

| Ruf | Wer | Was |
|---|---|---|
| `GET /about` | alle | Vertrag, Version, Adressen; der erste Ruf der Plattform legt ihre Area an (`k`, sonst `oaap-k`) |
| `GET /stats?day=JJJJ-MM-TT` | wer die Area verantwortet (`area=`), die Plattform ihre | je Link eines Tages: Aufrufe, geschätzte Besucher, Herkunft (nur Host), Geräteklasse, Kampagne, Kanal, Besitzer; Aufrufe und Besucher ohne Automaten, die zählt `bots` (seit 0.8.2) |
| `GET /links?updated_since=` | wie `GET /links` | nur seitdem geänderte Links |
| `GET /follow`, `PUT /follow` | nur die Plattform selbst (nicht im Namen einer App) | die Hosts, zu denen der Rücklauf geht: `{"hosts": [...]}`, höchstens 500 (seit 0.9, Vertrag 0.2) |

Die Area der Plattform ist für niemanden sonst offen und speichert auf der
Stufe **anonymous**: Herkunft, Gerät und Browser, aber keine Adresse, keinen
User-Agent und keine Sprache. Verschiedene Besucher je Tag werden über einen
Tages-Salz geschätzt, der am nächsten Tag ersetzt wird. Ruft eine App über die
Plattform, nennt das Gateway die App als **Besitzer** des Links; sie sieht und
ändert nur ihre eigenen Links.

**Rücklauf (seit 0.9).** Die Plattform teilt mit, welche Hosts dem Mandanten
gehören (`PUT /follow`). Führt ein Link der Plattform-Area mit Kampagne per
https auf einen dieser Hosts, hängt der Wegweiser beim Weiterleiten
`utm_campaign=<Kurzname der Kampagne>` und, wenn der Link einen Kanal hat,
`utm_source=<Kanal>` an. So zählt die Seitenstatistik der Zielinstanz, wer
über die Kampagne kam. Trägt das Ziel schon ein `utm_campaign`, bleibt es,
wie es ist. Links zu fremden Seiten und Links anderer Areas bleiben
unverändert.

## Etikett, gültig ab, Seite davor und danach (seit 0.10, Vertrag 0.3)

Für Werbung mit Laufzeit, die eine App aus ihren eigenen Daten anlegt:

| Feld / Ruf | Was |
|---|---|
| `ref` | eigenes Etikett zum Wiederfinden, z. B. `sponsor:17:display`: 1–100 Zeichen aus `A-Z a-z 0-9 : . _ -`. Eindeutig je App (über die Plattform) bzw. je Person; ein vergebenes Etikett antwortet `409` mit `error.code = ref_taken` und dem vorhandenen Link |
| `GET /links?ref=…` | die eigenen Links mit diesem Etikett |
| `GET /links/ref/{ref}` | der eigene Link mit diesem Etikett, sonst `404` |
| `PUT /links/ref/{ref}` | anlegen (`201`) oder ändern (`200`) – dieselben Felder wie `POST /links` und `PATCH /links/{id}` |
| `DELETE /links/ref/{ref}` | löschen; das Etikett ist danach wieder frei |
| `valid_from` (Weiterleitung) | gültig ab; vorher führt der Link nicht zum Ziel. Muss vor `expires_at` liegen |
| `fallback_url` (Weiterleitung) | wohin der Link **vor Beginn und nach Ablauf** führt (`302`, nur `http(s)`); leer = neutrale Seite „Hier ist nichts“ (`404`). Ein abgeschalteter Link zeigt immer die neutrale Seite |

Aufrufe vor Beginn zählen als `not_yet`, nach Ablauf als `expired` – beides
nicht als Aufruf in `stats`.

## MCP-Tür

Für Assistenten gibt es unter `/mcp` vier Lesewerkzeuge: `wegweiser_search`,
`wegweiser_link_read`, `wegweiser_areas`, `wegweiser_campaigns` – mit denselben
Rechten wie die Seite.
