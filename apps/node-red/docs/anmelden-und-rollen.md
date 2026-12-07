# Anmelden und Rollen

## Wer kommt hinein

| Wer | Editor `/editor` | Dashboard `/dashboard` |
|---|---|---|
| Mitglied einer **Bearbeiter-Gruppe** (Rolle admin oder keyuser) | bearbeiten, Flows ausrollen, committen | sehen |
| Verwaltung (admin, keyuser) ohne Bearbeiter-Gruppe | nur lesen | sehen |
| Alle anderen Menschen des Mandanten (user) | – | sehen |
| Partner, Gäste, Anonyme | – | – |

Die Plattform lässt erst durch ihre Route; dahinter meldet Node-RED Dich
selbst über denselben Anmeldedienst an.

## Bearbeiter-Gruppen

Bearbeiten darf, wer bei der Anmeldung Mitglied einer dieser Gruppen ist:

- der Gruppe aus der Einstellung `OAAP_NR_EDIT_GROUP` (Vorgabe
  `/oaap-verwalter`),
- jeder Gruppe, die ein Aufbau über die Einrichtungstür hinzugefügt hat
  (z. B. `/Teams/halle`).

Geprüft wird bei der **Anmeldung**. Wer neu in die Gruppe kommt, meldet sich
einmal ab und wieder an. Wer aus der Gruppe fällt, verliert das Recht
spätestens nach acht Stunden, dann läuft die Sitzung im Editor ab.

## Ohne Anmeldedienst

Hat die Instanz noch keinen Client beim Anmeldedienst, meldet sich niemand
im Editor an. Das Dashboard läuft trotzdem.
