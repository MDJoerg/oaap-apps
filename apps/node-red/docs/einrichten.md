# Einrichten

## 1. Installieren und Anmeldung anschließen

```
oaap app install node-red --tenant <mandant> --name <kurzname>
oaap idp app <connector> --instance <instanz>
```

Der zweite Schritt legt den Client beim Anmeldedienst an (Rücksprungadresse
`/editor/auth/strategy/callback`, Gruppen im Token). Ohne ihn meldet sich
niemand im Editor an.

## 2. Wer bearbeitet

- `OAAP_NR_EDIT_GROUP` – die Realm-Gruppe mit vollem Pfad
  (Vorgabe `/oaap-verwalter`). Leer heißt: nur die Gruppen der
  Einrichtungstür.
- Weitere Gruppen legt ein Aufbau des Mandanten über die Einrichtungstür an
  (Art `editors`, z. B. `{"kind": "editors", "id": "/Teams/halle"}`).

Für jeden Zweck eine eigene Instanz (Team, Projekt, Halle) – jede hat ihre
eigenen Bearbeiter und ihre eigenen Schlüssel.

## 3. Palette (weitere Knoten)

| `OAAP_NR_PALETTE` | Wirkung |
|---|---|
| `off` (Vorgabe) | nichts installierbar; nur die eingebauten Knoten und Dashboard 2.0 |
| `allowlist` | nur die Module aus `OAAP_NR_PALETTE_ALLOW`, z. B. `node-red-contrib-modbus` |
| `open` | alles aus der Registry – **nur für Test- und Demo-Systeme** |

```
oaap app config set <instanz> OAAP_NR_PALETTE allowlist
oaap app config set <instanz> OAAP_NR_PALETTE_ALLOW node-red-contrib-modbus
```

Danach die Instanz neu starten. Hochladen von Modul-Dateien ist immer aus.

## 4. Zugangsdaten

`OAAP_NR_CREDENTIAL_SECRET` wird erzeugt und verschlüsselt die Zugangsdaten
der Knoten (Kennwörter von MQTT-Brokern, Datenbanken, APIs). Nie ändern:
sonst kann Node-RED die gespeicherten Zugangsdaten nicht mehr lesen.

## 5. Sicherung

Alles liegt im Speicher `data`: Flows, Projekte, Zugangsspeicher, der
eigene SSH-Schlüssel der Instanz (`/data/oaap/git`).

## 6. Test → Produktion über Forgejo (ab 0.3.0, Plattform 0.1.491)

Ein Paar aus Testinstanz `<name>-test` und Produktionsinstanz `<name>` im
selben Mandanten, dazu ein Forgejo des Mandanten (ab 15.0.11+oaap.5) mit
der Organisation des Mandanten.

1. Testinstanz installieren (`--channel test`), im Editor unter
   *Projekte* ein Projekt anlegen (ohne eigenes Remote).
2. Repository anschließen:

   ```
   sudo oaap app flows connect <mandant>-<name>-test --forgejo <mandant>-git
   ```

   Die Plattform legt `<mandant>/<name>` in Forgejo an, trägt den
   Schlüssel der Testinstanz als schreibenden Deploy-Schlüssel ein und
   verbindet beide über einen App-Link. SSH bleibt dabei intern, kein Port
   ist offen.
3. Im Editor committen. Die Instanz pusht jeden neuen Commit selbst, binnen
   einer halben Minute. Wer committet, steht als Autor im Commit.
4. Promotion wie gewohnt (Portal oder `oaap app promote`). Mit geht genau
   der Commit, den die Testinstanz läuft. Sind die deployten Flows nicht
   committet oder noch nicht gepusht, lehnt die Promotion ab, bevor etwas
   installiert ist.
5. Zurück: `sudo oaap app flows release <mandant>-<name> --previous`.
   Stand ansehen: `sudo oaap app flows status <instanz>`.

Auf einer Produktionsinstanz, die einen Stand aus Test bekam, liest der
Editor nur – auch für die Bearbeiter-Gruppe. Eine Produktionsinstanz ohne
Testpartner bleibt bearbeitbar.

**Zugangsdaten gehen nie mit.** Test spricht mit Testsystemen, Produktion
mit echten. Knoten mit Zugangsdaten haben nach der ersten Freigabe in
Produktion leere Felder; Adressen und Schlüssel daher am besten aus
Umgebungswerten (`${OAAP_…}`) oder Destinationen nehmen.

## 7. Dashboard ohne Anmeldung und Ziele (ab 0.4.0, Plattform 0.1.492)

**Hallenanzeige.** Das Dashboard einer Instanz lässt sich ohne Anmeldung
öffnen: im Portal auf der Seite der Instanz, Reiter **Zugang**, Karte
**Ohne Anmeldung**, mit dem Haken als zweiter Bestätigung. Auf der
Kommandozeile:

```
sudo oaap app public <instanz> open /dashboard --confirm-public
sudo oaap app public <instanz> close /dashboard
```

Geöffnet wird immer das **ganze** Dashboard. Dashboard 2.0 schickt jedem
Betrachter alle Seiten und alle Werte. Für eine Hallenanzeige nimmst Du
deshalb eine eigene Instanz, die nur zeigt, was dort hängen darf.
Knöpfe und Eingaben bleiben bedienbar: Wer die Adresse kennt, kann damit
Flows auslösen. Der Editor und die HTTP-Eingänge bleiben hinter der
Anmeldung. Die Plattform bremst die offene Route wie jede öffentliche
(Karte **Drosselung öffentlicher Routen**). Eine Generalprobe öffnet nie;
Wartung und die Anmeldepflicht der Instanz gehen vor.

**Ziele nach außen.** Reiter **Netz**, Karte **Ziele nach außen**, zeigt,
mit wem die laufenden Flows sprechen: HTTP, MQTT, TCP, UDP, WebSocket und
Knoten erlaubter Zusatzmodule mit Host und Port. Gezeigt werden nur Schema,
Host und Port, nie Pfad, Query oder Benutzer. Ziele, die erst zur Laufzeit
feststehen (`msg.url`, `{{…}}`, `${…}`), stehen nur mit ihrem Knotentyp da.
Gelesen wird auf Knopfdruck und nach jeder Freigabe aus Test:

```
sudo oaap app targets <instanz>
```

## Rechte je Instanz

Was eine Instanz im Zwilling und bei den Ereignissen darf, vergibst Du je
Instanz: im Portal auf der Seite der Instanz, Reiter **Netz**, Karte
**Rechte je Instanz** (ab Plattform 0.1.488). Dort steht jedes Recht mit
„Entziehen“, darunter je Art ein Formular. Vergeben dürfen der Server-Admin
und der Mandanten-Admin. Auf dem Knoten geht dasselbe so:

```
oaap app rights <instanz>
oaap app rights <instanz> grant read StockArticle
oaap app rights <instanz> grant write StockArticle --group sortiment.article
oaap app rights <instanz> grant publish app.nodered.<instanz>.alarm.raised.v1 --title "Alarm ausgelöst"
oaap app rights <instanz> grant subscribe app.vorgaenge.case.statuschanged.v1 --why "Status der eigenen Vorgänge"
oaap app rights <instanz> revoke read StockArticle
```

- **read / write**: ein Typ des Zwillings. Schreiben heißt: Die Instanz
  legt Objekte des Typs an und schreibt deren Gruppen, wie ein
  Integrations-Client.
  Ein neues Objekt braucht eine Gruppe seines Typs: Nenne sie beim
  Schreiben mit (`--group`, im Portal das Feld *Gruppe*). Die Instanz legt
  damit eigene Objekte an; Gruppen, die eine andere App angelegt hat,
  bleiben deren.
- **publish**: ein eigener Typ der Instanz, immer unter
  `app.nodered.<instanz ohne Bindestriche>.`.
- **subscribe**: ein Typ, den die Instanz empfängt. Typen anderer Apps
  brauchen zusätzlich deren Freigabe (`oaap events grant`).

Die erste Vergabe startet die Instanz einmal neu, damit sie ihren Schlüssel
bekommt. Jede Vergabe und jeder Entzug steht im Audit-Log des Mandanten.

## Ein Modell für Flows ohne Person

Für den Knoten „oaap ai“ in Flows ohne angemeldete Person ordnest Du der
Instanz eine Destination `ki` zu (`oaap destination bind <instanz> <destination>`).
Ohne sie fragt der Knoten das KI-Gateway nur im Auftrag einer Person.

