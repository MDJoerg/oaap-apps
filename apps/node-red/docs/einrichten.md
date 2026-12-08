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

Alles liegt im Speicher `data`: Flows, Projekte, Zugangsspeicher. Projekte
können zusätzlich nach Forgejo gepusht werden (Versionierung im Editor
unter „Projekte“). Test → Produktion über einen freigegebenen Commit folgt
mit RFC-0146 Stufe 3.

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

