# Knoten der Plattform

In der Palette gibt es die Gruppe **OAAP**. Ihre Knoten sprechen mit der
Plattform, ohne dass Du einen Schlüssel einträgst: Die Plattform gibt der
Instanz ihre Türen selbst.

| Knoten | Wozu |
|---|---|
| **oaap case** | einen Vorgang eröffnen, z. B. bei einer Störung; oder die Eingänge lesen |
| **oaap twin** | Objekte im digitalen Zwilling lesen und schreiben |
| **oaap event out** | ein Ereignis an andere Apps des Mandanten senden |
| **oaap event in** | Ereignisse empfangen, die dieser Instanz zustehen |
| **oaap ai** | ein Sprachmodell fragen |
| **oaap mcp** | ein Werkzeug an einem MCP-Gateway rufen |

## Vorgänge

Jede Instanz darf Vorgänge eröffnen. Gib dem Knoten einen Titel (oder
`msg.topic`), den Inhalt in `msg.payload` und, wenn Du willst, einen Eingang.
Zurück kommt die Nummer des Vorgangs.

## Zwilling und Ereignisse: Rechte je Instanz

Welche Typen eine Node-RED-Instanz im Zwilling lesen oder schreiben darf und
welche Ereignisse sie senden oder empfangen darf, legt die **Verwaltung je
Instanz** fest. Eine Instanz für die Halle braucht andere Typen als eine für
den Einkauf. Ohne Vergabe antwortet der Zwilling mit 403, und der Knoten
zeigt den Satz rot an.

Eigene Ereignistypen einer Instanz beginnen mit
`app.nodered.<instanz>.`, zum Beispiel
`app.nodered.inv1flows.alarm.raised.v1`. Wie die Verwaltung sie vergibt:
[Einrichten](einrichten.md#rechte-je-instanz).

## KI und MCP: im Auftrag einer Person

Ein Sprachmodell oder ein MCP-Werkzeug ruft der Knoten **mit den Rechten der
Person, die den Flow angestoßen hat**. Dazu beginnt der Flow mit
**HTTP-in**: Du öffnest seine Adresse angemeldet über die Plattform, und der
Knoten reicht Deine Anmeldung weiter. Eine Anmeldung gilt dafür fünf
Minuten.

Ein Flow ohne Person, etwa nach Zeitplan, bekommt kein MCP. Ein
Sprachmodell bekommt er nur, wenn die Verwaltung der Instanz eine
**Destination ki** zuordnet; der Schlüssel dazu bleibt auf der Plattform.
