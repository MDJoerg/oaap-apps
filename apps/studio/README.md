# OAAP Studio

Verwaltung der **Entwicklungsvorhaben**, Erzeugung der **KI-Briefings** —
und seit 0.2 die andere Seite desselben Wegs: das **fertige Paket**, das
aus so einem Briefing entsteht, prüfen und auf die Test-Instanz ausrollen.

Das Studio ist bewusst eine ganz normale OAAP-App aus dem Store und kein
Portal-Bestandteil: Unsere eigenen Funktionen gehorchen denselben Regeln
wie die Apps unserer Anwender (Dogfooding), und das Portal bleibt schlank.

## Was es kann

### Vorhaben und Briefing (seit 0.1.0)

- **Vorhaben verwalten** — Liste (Listenbericht) und Objektseite je Vorhaben,
  mit genau den Angaben, aus denen ein Briefing entsteht: Ziel, Zielanwender,
  Umfang der ersten Version, App-Typ, Status, Repository, Test-Instanz.
- **Briefing erzeugen** — auf Knopfdruck ein vollständiges Markdown-Briefing
  für die KI: fachlicher Auftrag in den Worten des Auftraggebers plus alle
  verbindlichen Plattformregeln (Contract-Verweis, Manifest, Gateway-Login,
  Storage, Oberflächenkonventionen, Deploy-Hook, Postkasten-Regeln).
  Herunterladen als `<vorhaben>-briefing.md`, ins Projektverzeichnis legen,
  KI starten.

### Pakete (seit 0.2.0, RFC-0019)

- **Paket prüfen** — die ZIP hochladen, die die KI abliefert. Das Studio
  liest das Inhaltsverzeichnis und das `oaap-app.yaml` daraus (es entpackt
  **nichts**), hält das Manifest gegen die Plattformregeln und meldet
  vorab, woran der Knoten beim Entpacken abbräche: absolute Pfade, `..`,
  Symlinks.
- **Vorhaben füllen** — App-Kennung, Typ und Version kommen aus dem
  Manifest, statt abgetippt zu werden.
- **Rahmen-Vorschau** — was sich gegenüber dem zuletzt geprüften Paket
  ändert und deshalb eine Bestätigung im Portal braucht: neue öffentliche
  Routen, neue Speicher, neue Ports am Gateway vorbei. Dazu die harten
  Ablehnungsgründe (andere App-Kennung, unveränderte Version).
- **Ausrollen** — der Drei-Phasen-Weg aus RFC-0019 §2 gegen den
  Deploy-Hook der Test-Instanz: anmelden, Freigabe abholen, hochladen.
  Ablehnungen des Knotens stehen wörtlich da, mit einem Satz dazu, was zu
  tun ist.
- **Deployment-Zettel** — das Blatt für die Projekt-KI: Adressen, Ablauf
  als Befehle, alle Ablehnungsgründe, Grenzen. Als Datei zum Herunterladen.
- **Erste Instanz anlegen** (seit 0.2.1) — gibt es die Instanz noch nicht,
  gibt es auch keinen Deploy-Token. Dann stellt ein `server_admin` im
  Portal eine **Anlege-Erlaubnis** für genau diesen Namen aus (einmal
  verwendbar, 30 Minuten, Test-Kanal, widerrufbar) und der Anwender trägt
  sie statt des Tokens ein. Für das Studio ändert sich dabei **nichts**:
  derselbe Drei-Phasen-Weg, dieselben Prüfungen. Danach entsteht die
  Instanz, die Erlaubnis ist verbraucht, und jede weitere Fassung läuft
  über ein normales Deploy-Token.
- **„Ausgang unklar" statt falscher Ablehnung** — bleibt eine Antwort aus
  (ein kleiner Knoten baut länger, als das Studio wartet), sagt das Studio
  das, statt „abgelehnt" zu behaupten: Der Knoten rollt derweil weiter aus,
  und sein Protokoll ist das verbindliche.

### Verteilte Test-Instanzen (seit 0.3.0)

Anlass war ein echter Durchlauf: Am 23.08.2026 hat Jörg aus dem Studio auf
`oaap-demo` heraus eine Test-Instanz auf `oaapx01` angelegt und sie dort
produktiv gesetzt — über eine Knotengrenze hinweg, nur mit Portal und
Studio. Funktioniert hat das (die Anlege-Erlaubnis und das Paket reisen
ohnehin), aber das Studio wusste nichts davon: Es leitete seine
Portal-Verweise aus dem **eigenen** Hostnamen ab und zeigte damit auf
einen Knoten, auf dem die Instanz nicht liegt.

- **Der Zielknoten ist ein Begriff.** Er steht auf der Seite des
  Vorhabens, mit der Quelle dazu: aus dem **Deploy-Hook** (dorthin gehen
  die Pakete tatsächlich — was dort steht, gilt), aus dem Feld
  **„Zielknoten"** (für die Zeit, bevor es einen Hook gibt) oder als
  ausgewiesene **Vermutung** „der Knoten, auf dem dieses Studio läuft".
  Widersprechen sich Hook und Feld, gewinnt der Hook — und der
  Widerspruch wird benannt statt stillschweigend aufgelöst.
- **Zwei Instanzen je Vorhaben.** Neben der Test-Instanz steht jetzt die
  **Produktiv-Instanz**; beide verlinken auf ihre Seite im Portal *des
  Zielknotens*. Fehlt die produktive noch, sagt die Karte, wo sie
  entsteht (Portal des Zielknotens, Seite der Test-Instanz, RFC-0020) und
  wie sie üblicherweise heißt.
- **Zustand beider Instanzen** — optional, über die lesende
  Flotten-Auskunft des Zielknotens (`oaap.fleet.status`, RFC-0021):
  Version, Kanal, Ampel, veröffentlichte Adressen samt DNS-Urteil des
  Knotens und die `attention`-Einträge, die genau diese Instanzen
  betreffen. Sagt der Knoten einen anderen Kanal als erwartet, steht das
  daneben. Eine Instanz, die der Knoten **nicht kennt**, wird als solche
  ausgewiesen — nach einem Umzug oder bei einem Tippfehler ist das genau
  die Auskunft, die man braucht.
- **Zielknoten in Zettel und Briefing.** Beide Blätter werden auf einem
  fremden Rechner gelesen; sie nennen deshalb die Adresse des Knotens,
  die Seiten beider Instanzen und den Satz, dass ein Studio auf einem
  anderen Knoten daran nichts ändert.
- **Der Weg zur Instanz selbst (0.3.2).** Bis dahin konnte das Studio
  nur auf die *Portalseite* einer Instanz verweisen — die Instanz selbst
  hatte keine Adresse, die es kannte, solange niemand eine eigene
  registriert hatte. Seit Schema `oaap.fleet.status` 0.3 nennt der
  Knoten je Instanz ihren **automatischen Namen**
  `<instanz>.<knoten>`, und das Studio verlinkt ihn. Das Urteil daneben
  beantwortet bewusst eine andere Frage als ein DNS-Urteil — nämlich
  *ob die Instanz unter diesem Namen auf ihrem Knoten erreichbar ist*
  (Route vorhanden, App antwortet) — und sagt ausdrücklich **nichts**
  über TLS oder Zugang von außen. Eine eigene registrierte Adresse
  (RFC-0009) gewinnt in der Anzeige, weil sie die ist, die in Clients
  steckt.

- **Keine Behauptung über Produktiv (0.3.1).** Beim ersten Rollout stand
  „Noch nicht produktiv" neben einem Knoten, der die Instanz sehr wohl
  als produktiv meldete — im Vorhaben war bloß kein Name eingetragen.
  Jetzt fragt das Studio erst den Knoten: Findet es dort eine produktive
  Instanz unter dem üblichen Namen, zeigt es sie **als Fund
  gekennzeichnet** („der Knoten hat sie, das Vorhaben nennt sie nicht")
  und bittet um den Eintrag. „Noch nicht produktiv" bleibt dem Fall
  vorbehalten, in dem der Knoten wirklich nichts hat. Dasselbe Prinzip
  wie „Ausgang unklar": nichts behaupten, was man nicht weiß.

### Die Bestätigungs-Schleife, die wir selbst gebaut hatten (0.3.3)

Am 24.08.2026 drehte sich ein Deployment auf oaapx01 dreimal im Kreis:
abgelehnt („würde erweitern, wer die Instanz erreichen darf") → Mensch
bestätigt im Portal → wieder abgelehnt. Ursache waren zwei richtige
Regeln, die zusammen eine Falle ergeben: Eine Bestätigung gilt für
**genau das angemeldete Manifest** (RFC-0019), und eine unveränderte
`app.version` wird hart abgelehnt. Die KI zählte also nach jeder
Bestätigung pflichtschuldig hoch — womit die Bestätigung nicht mehr
passte.

Pflichtschuldig deshalb, weil **dieser Zettel es ihr so gesagt hat**.
Er sagt es jetzt genauer: Nach einer Bestätigung wird dasselbe Paket
Byte für Byte erneut angemeldet, und die Regel gegen unveränderte
Versionen greift dort nicht — sie vergleicht mit dem, was
*installiert* ist, und das bestätigte Paket ist es nicht. Briefing,
Zettel und Hilfeseite tragen den Hinweis; der Knoten sagt es seit
Referenz 0.1.47 zusätzlich in der Ablehnung selbst.

### Projekte onboarden, die es schon gibt (seit 0.4.0)

Bis 0.3 führte der einzige Weg zu den Regeln der Plattform über ein
Vorhaben. Für ein Projekt, das längst entwickelt wird und dem nur noch
das Deployment fehlt, hieß das: eine Karteileiche anlegen, um an ein
Dokument zu kommen. Unter **Onboarding** (Kopfzeile, oder Karte auf der
Startseite) gibt es deshalb zwei Dateien ohne jedes Vorhaben:

- **Plattform-Briefing** (`oaap-plattform-briefing.md`) — alles
  Verbindliche: Gateway und Identität, Manifest, Oberfläche, **Benutzer
  und fachliche Rechte**, was ein Paket erfüllen muss, wie es in drei
  Phasen ankommt, Postkasten-Regeln. Ohne fachlichen Auftrag.
- **Starter-Paket** (`oaap-starter-<version>.zip`, Ordner `oaap-starter-<version>/` darin) — das kleinste vollständige
  Paket: kommentiertes Manifest, Dockerfile, eine App, die Identität aus
  den Kopfzeilen liest, unter `/data` zählt und `/healthz` beantwortet.
  Quelle ist das Verzeichnis [`starter/`](starter/).

**Ein Erzeuger, zwei Ausgaben.** Der Plattformteil steht genau einmal im
Quelltext (`_sec_platform`, `_sec_ui`, `_sec_users`, `_sec_collab`) und
geht sowohl ins Plattform- als auch ins Vorhaben-Briefing. Zwei getrennt
gepflegte Texte über dieselbe Sache wären der sichere Weg in die Drift —
einer wird geändert, der andere nicht, und niemand merkt es (das
Argument von RFC-0014). `test_pages.py` prüft deshalb nicht nur, dass
beide Blätter erscheinen, sondern dass ein bestimmter Satz **wortgleich**
in beiden steht.

**Das Starter-Paket prüft sich selbst.** Es wird aus den echten Dateien
gepackt und in `test_pkg.py` durch denselben Prüfer geschickt, durch den
fremde Pakete gehen — mit der Erwartung: ausrollbar, **kein einziger
Befund**. Ändern sich die Manifest-Regeln, fällt das hier auf und nicht
beim Anwender. Zusätzlich validiert es gegen das veröffentlichte
JSON-Schema (`oaap-spec/schema/validate.py`).

**Beide Dateien enthalten nichts Privilegiertes**: keinen Deploy-Token,
keine Anlege-Erlaubnis, keine Adresse einer Instanz. Sie dürfen
weitergegeben werden, ohne dass damit ein Zugang weitergegeben wird —
Adresse und Token gehören zu einer bestimmten Instanz und werden
getrennt übergeben. Das ist dieselbe Trennung wie beim
Deployment-Zettel.

**Neu im Text: „Benutzer und fachliche Rechte".** Das Muster steht seit
dem 04.08.2026 im App Deployment Contract, stand aber in keinem
Briefing: Die Plattform entscheidet, *wer* jemand ist und *ob* er die
App betreten darf — die App entscheidet, wer er *darin* ist. Der
Abschnitt sagt auch ausdrücklich, was es **nicht** gibt
(Selbstregistrierung mit Fremdkonten, zentrale Vergabe fachlicher
Rollen) und bittet um einen Brief, statt dass jede App sich ihre eigene
Anmeldung baut.

**0.4.1: Farbe ist Empfehlung, nicht Pflicht.** Der Abschnitt
„Oberfläche" nannte `#2563eb` als Leitfarbe und war damit strenger als
die Design-Guidelines, die nur für Plattform-Oberflächen verbindlich
sind. Aufgefallen beim Onboarding des Handball-Infoboards (Fiori-Look).
Verbindlich bleiben: keine externen Ressourcen, Deutsch, 44 px, Listen
und Objektseiten.

**0.4.2: Zugänge ohne Browser-Anmeldung.** Neuer Abschnitt in beiden
Briefings: **Programme** bekommen API-Schlüssel der Plattform (RFC-0027)
statt einer `public`-Route mit eigenem Schlüssel; **Geräte ohne
Benutzer** bekommen `public` mit eigenem Schlüssel, samt der Fakten, die
bis dahin nirgends im Briefing standen (Kopfzeilen fehlen immer, Bremse,
Protokoll mit Pfad → Schlüssel ins Fragment, keine `public`-Route in der
Generalprobe). Dazu im Plattformteil: Mandanten, Netz, Bau-Grenzen,
offene WebSockets. Inhaltlich gleich mit Contract v0.6. Anlass: Das
Handball-Infoboard plante für beide Fälle `public`-Routen.

### Hilfe für den Chat (seit 0.6.0, RFC-0094)

Das Studio bringt seine Anwenderhilfe mit: Manifest 0.17, `docs:` mit dem
Hilfsprodukt `studio` aus dem Ordner [`docs/`](docs/) — Überblick,
Vorhaben und Briefing, Onboarding, Paket prüfen und ausrollen, Zielknoten
und Zustand, Deploy-Token und Anlege-Erlaubnis, FAQ. Der Knoten gibt den
Ordner beim Installieren an die Hilfe des Mandanten weiter; dort und im
Chat (`help_search`) ist er für **keyuser** und **admin** sichtbar — für
dieselben Rollen, die das Studio betreten dürfen. Diese README bleibt der
Entwicklertext; `docs/` ist für Anwender geschrieben. `docs/` kommt nicht
ins Image (das Dockerfile zählt seine Dateien einzeln auf).

### Briefing und Starter auf Manifest 0.23 (0.9.0)

Auf Jörgs Frage, ob Briefing und Starter-Paket aktuell sind: nein. Das
Briefing endete bei Manifest 0.18, der Paketprüfer bei 0.19, der Knoten
kennt 0.23. Und das Starter-Paket trug `docs.readers: [user]` — ein Wort,
das der Knoten ablehnt; der Prüfer des Studios sah `docs` gar nicht an und
meldete „ohne Befund“. Jetzt:

- **Briefing:** Tabelle „Was die Plattform Dir bietet“ mit Hilfe (`docs`),
  Ereignissen (`events`), Einladen (`people`), Einrichtungstür (`setup`),
  Assistenten-Vorlagen, fremdem Inhalt und eigener Anmeldung; die drei
  Tatsachen `OAAP_EGRESS`, `OAAP_IDENTITY_HEADERS`, `OAAP_PORTAL_URL`;
  `readOnlyHint: true` für lesende MCP-Werkzeuge; die sieben
  Identitäts-Kopfzeilen.
- **Starter-Paket 0.4.0:** Manifest 0.23, `readers: [end-user, power-user,
  admin]`, die neuen Blöcke auskommentiert mit Erklärung; die Startseite
  zeigt auch Ereignisse, Einladen, Einrichtungstür, eigene Anmeldung und
  ob das Netz nach außen offen ist. Geprüft mit der Prüfung des Knotens
  (`appctl.validate_manifest`) — aktiv und mit allen Blöcken einkommentiert.
- **Paketprüfer:** kennt 0.23 und die vier neuen Blöcke, prüft `docs`
  (`readers`, `kinds`) wie der Knoten und meldet `assistant_templates`,
  `mcp_content`, `mcp_store` ohne MCP-Tür als Fehler.

Dazu in `oaap-spec`: Contract v0.10 und das JSON-Schema bis 0.23.

### Seiten mit Gestalt, Manifest 0.25, Betrieb im Briefing (0.9.1)

Jörg, 04.12.: „Die App hat Layout-Probleme.“ Jede Seite stand ohne
Schrift, Farben und Kopfleiste da. Ursache: die CSP aus 0.1
(`style-src 'unsafe-inline'`, kein `'self'`, kein `script-src`). Seit 0.7
lädt jede Seite Kit und Rahmenskript unter `/platform/` — der Browser
blockierte beide still. Jetzt dieselbe CSP wie `help` und `recherche`.
Zweiter Fehler: In zweispaltigen Bereichen war der Hinweis eines Feldes
eine eigene Rasterzelle und rutschte in die Nachbarspalte; `field()` gibt
jetzt eine Zelle (`<div class="field">`) zurück.

Abgleich mit dem Knoten (0.1.423): Studio kannte Manifest 0.23, der Knoten
0.25. Und das Briefing zeigte im `docs:`-Beispiel noch `readers: [user]`.

- **Briefing:** Kurzlinks (`shortlinks`, 0.24) und `open` (0.25) in der
  Tabelle, `OAAP_INSTANCE_NAMES` als vierte Tatsache, `readers` korrigiert,
  neuer Abschnitt **„Betrieb: Tempo, Beobachtung, Webseite“** — was das
  Gateway schon tut (Kompression, Grundkopfzeilen, `noindex` auf Test,
  KI-Abrufer, Seitenstatistik ohne Cookie, Verlauf und Neustarts) und was
  nur die App kann, in den Punkten des Seiten-Checks (RFC-0141).
- **Starter-Paket 0.5.0:** Manifest 0.25, `shortlinks` und `open`
  auskommentiert, eine eigene CSP mit `'self'`, die Startseite zeigt die
  Kurzlink-Tür und `OAAP_INSTANCE_NAMES`. Mit `appctl.validate_manifest`
  geprüft, aktiv und mit den neuen Blöcken.
- **Paketprüfer:** kennt 0.25, prüft `shortlinks`, `provides` und `open`
  wie der Knoten (`open_errors`).

Dazu in `oaap-spec`: Contract v0.11 (Manifest 0.24/0.25, Abschnitt
„Operating on OAAP“).

## Bewusste Entscheidungen

- **Keine Deploy-Token im Studio.** Diese Entscheidung aus 0.1 gilt
  wörtlich weiter — auch jetzt, wo das Studio ausrollen kann. Der Token
  wird im Portal erzeugt, gehört dem Anwender (Passwortmanager) und wird
  **bei jedem Upload einzeln eingegeben**. Das Studio hält ihn für die
  Dauer einer Anfrage und legt ihn nirgends ab: nicht in der Datenbank,
  nicht im Backup, nie in einer URL und nie in einer Logzeile (das Gateway
  protokolliert vollständige URIs samt Query-String).
  Wirkung: Im Ruhezustand gibt es hier nichts zu holen, und in jedem
  Deployment über das Studio steckt ein Mensch.
- **Kein Sonderrecht beim Ausrollen.** Das Studio läuft denselben Ablauf
  wie die Projekt-KI, gegen denselben Hook, mit demselben Token — die
  Plattform kann es von jedem anderen Client nicht unterscheiden, und alle
  Prüfungen greifen unverändert. Es ist damit **keine zweite
  Steuerungsebene**.
- **Der Flotten-Schlüssel ist kein Bruch dieser Regel — aber er braucht
  eine Begründung.** Seit 0.3 kann das Studio einen Schlüssel *halten*:
  je Zielknoten einen Flotten-Schlüssel, um den Zustand der beiden
  Instanzen zu lesen. Die Regel oben meint das Recht, etwas zu
  **verändern**, und genau das bleibt beim Anwender — der Deploy-Token
  wird weiterhin bei jeder Handlung eingegeben. Ein Flotten-Schlüssel
  kann laut `oaap.fleet.status` §2 **ausschließlich** `GET /fleet/status`
  lesen: keine Sitzung, keine Rollen, kein anderer Weg, kein Schreibweg;
  und was er liest, sind laut §3.1 Fakten, nie Geheimnisse (keine Tokens,
  keine Konfigurationswerte, keine Quell-URLs). Er ist damit nicht mehr
  wert als ein Blick auf die Gesundheitsseite. Ihn **nicht** zu
  hinterlegen ist eine gültige Betriebsart: Dann fehlt genau diese
  Anzeige und sonst nichts.
- **Das Studio ist kein zweites FleetView.** Es pollt nicht im Takt und
  hebt keinen letzten bekannten Stand auf: Es fragt beim Aufschlagen der
  Seite nach, hält die Antwort ~30 s vor (damit ein Seitenaufbau nicht
  jedes Mal an einem fernen Knoten hängt) und sagt ehrlich, wenn es keine
  bekam. Wer die Landschaft über die Zeit beobachten will, nimmt
  FleetView (RFC-0021 §3). Der Preis dafür ist bewusste Doppelung: Beide
  Apps haben ihr eigenes `fleet.py`, weil jede App ihr eigener
  Bau-Kontext ist — eine gemeinsame Bibliothek ist notiert, aber sie
  wäre heute die vierte Baustelle für zwei Leser.
- **Prüfen heißt Vorschau, nicht Freigabe.** Verbindlich prüft der Knoten,
  noch einmal und vollständig. Die Oberfläche sagt das an jeder Stelle —
  ein Werkzeug, das „geprüft" sagt und dann doch abgelehnt wird, wäre
  schlimmer als eines, das gar nicht prüft.
- **Hochgeladene Pakete liegen nicht unter `/data`.** Sie sind
  Durchgangsware und würden sonst in jedem Backup dieser App landen. Das
  Artefakt aufzuheben ist Aufgabe des Knotens (RFC-0019 §4).
- **Eine Abhängigkeit: PyYAML.** 0.1 kam ohne aus. Seit 0.2 werden fremde
  Manifeste gelesen, und ein selbstgebauter YAML-Leser, der eine
  Schreibweise missversteht, würde ein Paket für gut erklären, das der
  Knoten ablehnt. PyYAML fällt ohne libyaml auf reines Python zurück — der
  Bau auf arm64 hat nichts zu kompilieren.
- **Zusätzlicher Schutz gegen fremde Formulare (CSRF).** Die Plattform
  schützt bereits über das Sitzungs-Cookie (`SameSite=Lax`, `HttpOnly`);
  die App lehnt schreibende Anfragen aus fremdem Ursprung zusätzlich selbst
  ab (`Sec-Fetch-Site`/`Origin`) — doppelter Boden, falls die App einmal
  anders betrieben wird.

## Rollen

`keyuser` und `admin` dürfen Vorhaben sehen und pflegen (Design-Guidelines:
„Studio — keyuser+"), Pakete prüfen und ausrollen; **Löschen** ist `admin`
vorbehalten. Das Gateway erzwingt den Zugang ohnehin, die App prüft
zusätzlich.

Ausdrücklich **nicht** `server_admin`: Das Recht zum Ausrollen ist der
Deploy-Token, den der Anwender im Augenblick der Handlung eingibt — nicht
eine Rolle, die das Studio zur Serververwaltung machte. Dasselbe gilt für
die Anlege-Erlaubnis: Sie wird **gegeben**, nicht gehalten. Einheitliche
Regel: **Das Studio hält nie ein Recht — alles Privilegierte gibt der
Anwender im Augenblick der Handlung.**

## Voraussetzungen fürs Ausrollen

- Eine **Test-Instanz** mit Deploy-Token (Portal → Instanzen →
  Instanzseite) — oder, wenn es sie noch nicht gibt, eine
  **Anlege-Erlaubnis** aus derselben Liste. Produktiv-Instanzen haben
  bewusst kein Token.
- Der Knoten muss die **Hook-Adresse** erreichen können, die im Vorhaben
  steht — das Studio ruft sie aus dem Container heraus auf. Bei einem
  öffentlichen Namen heißt das: Der Router muss die eigene öffentliche
  Adresse zurück ins Netz führen (NAT-Loopback).
- Für ZIP-Deployments ohne bestehende Instanz: Knotenprofil `dev`
  (RFC-0011). Das Anlegen geht dann entweder im Portal oder aus dem
  Studio heraus mit einer Anlege-Erlaubnis.

## Installation

```sh
sudo oaap app install https://github.com/oaap-platform/oaap-apps --path apps/studio
```

Oder im Portal unter „Store", sobald die Plattform-App-Liste als Quelle
eingetragen ist:

```sh
sudo oaap store add-source https://raw.githubusercontent.com/oaap-platform/oaap-apps/main/oaap-store.json
```

## Konfiguration

| Schlüssel                       | Bedeutung                                                    |
| ------------------------------- | ------------------------------------------------------------ |
| `STUDIO_CONTRACT_URL`           | Adresse des App Deployment Contract (steht im Briefing)      |
| `STUDIO_GIT_BASE`               | Basis-Adresse des eigenen Git-Hostings (z. B. Forgejo)       |
| `STUDIO_MAX_PACKAGE_MB`         | Größtes Paket, Vorgabe 64 (der Knoten nimmt bis 256 MB)      |
| `STUDIO_DEPLOY_TIMEOUT_SECONDS` | Geduld beim Deployment, Vorgabe 180                          |
| `STUDIO_PORTAL_URL`             | Adresse des eigenen Portals; leer = wird abgeleitet          |
| `STUDIO_FLEET_KEYS`             | geheim, optional: Flotten-Schlüssel je Zielknoten            |

`STUDIO_FLEET_KEYS` nimmt `knoten=schlüssel`-Einträge, getrennt durch `;`
oder Zeilenumbruch (`oaap.joomp.de=…`). Der Schlüssel wird **auf dem
Zielknoten** ausgestellt und hier eingetragen:

```sh
# auf dem Zielknoten, an der Maschine:
sudo oaap fleet key issue studio@oaap-demo

# auf dem Knoten, auf dem das Studio läuft:
sudo oaap app config set studio STUDIO_FLEET_KEYS \
  --append 'oaap.joomp.de=<schlüssel>'
```

`--append` (Runtime-Spec 0.2.15) hängt einen Knoten an, ohne die
bestehende geheime Liste neu eintippen zu müssen. Zurückgezeigt wird der
Wert nie; die Oberfläche weiß nur, für welche Knoten etwas hinterlegt
ist.

Daten liegen unter dem deklarierten Mount `/data` (SQLite) und werden
damit von `oaap backup create` gesichert. Eine Datenbank aus 0.1 oder 0.2
wird beim Start um die neuen Spalten ergänzt; es geht nichts verloren.
`instance` heißt in der Datenbank weiter so und meint die **Test**-Instanz
— der Name stammt aus 0.1, als es keine zweite gab; ihn umzubenennen hieße
eine Datenbank wandern lassen, ohne dass ein Anwender etwas davon hätte.

## Prüfungen

Vier Dateien, alle ohne Docker, ohne Knoten und ohne Netz:

```sh
python3 test_pkg.py     # Pakete lesen, Manifest prüfen, Rahmen-Vorschau
python3 test_deploy.py  # Upload-Leser und Drei-Phasen-Weg
python3 test_fleet.py   # Zielknoten, Flotten-Schlüssel, Vorhalten
python3 test_pages.py   # das Studio am Stück, gegen einen Papierknoten
```

`test_pages.py` startet den echten Handler und eine Gegenstelle, die
denselben Ablauf spricht wie die Plattform — Formular, Upload im Fluss,
Prüfung, drei Phasen, Ergebnisseite.
