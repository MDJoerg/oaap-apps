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
