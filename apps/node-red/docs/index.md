# Node-RED (Flows) – Überblick

Mit Node-RED verbindest Du Dinge, ohne ein Programm zu schreiben: Du ziehst
Knoten auf eine Fläche und verbindest sie mit Linien. Ein **Flow** holt zum
Beispiel alle fünf Minuten einen Messwert, rechnet ihn um und zeigt ihn auf
einem Dashboard; ein anderer hört auf einen MQTT-Broker und legt bei einer
Störung einen Vorgang an.

## Was es hier gibt

- **Editor** unter `/editor`: hier entstehen die Flows. Bearbeiten darf nur
  die Bearbeiter-Gruppe der Instanz; die Verwaltung des Mandanten sieht die
  Flows, ändert sie aber nicht, solange sie nicht in der Gruppe ist.
- **Dashboard** unter `/dashboard`: Seiten mit Zahlen, Diagrammen und
  Knöpfen, die sich live aktualisieren. Alle Menschen des Mandanten sehen sie.
- **HTTP-Eingänge** der Flows unter `/`: ein Flow kann eine Adresse
  anbieten, hinter der Anmeldung der Plattform. Unter `/dienst/…` rufen ihn
  auch andere Apps des Mandanten ohne Person, zum Beispiel ein Prozess der
  Vorgänge: [Einrichten](einrichten.md#8-flows-als-dienst-für-andere-apps-ab-050-plattform-01508).

## Anmelden

Du öffnest Node-RED über die Plattform. Bist Du schon angemeldet, kommst Du
ohne zweite Passwortabfrage in den Editor. Ob Du bearbeiten darfst,
entscheiden Deine **Gruppen** beim Anmeldedienst:
[Anmelden und Rollen](anmelden-und-rollen.md).

## Knoten der Plattform

Die Gruppe **OAAP** in der Palette eröffnet Vorgänge, liest und schreibt im
Zwilling, sendet und empfängt Ereignisse und fragt KI und MCP:
[Knoten der Plattform](plattform-knoten.md).

## Was die Plattform festlegt

- Der Knoten **Exec** (Befehle im Container ausführen) fehlt immer.
- **Function** (eigenes JavaScript) ist da, ohne fremde Module. Der Code
  läuft mit den Schlüsseln der Instanz – schreib dort keine Zugangsdaten
  hinein, sondern nimm die Zugangsdaten der Knoten (sie liegen verschlüsselt).
- Weitere Knoten aus dem Internet installiert der Editor nur, wenn die
  Verwaltung es für diese Instanz erlaubt: [Einrichten](einrichten.md).
- Verbindungen nach außen (HTTP, MQTT, Datenbanken) sind frei, solange der
  Mandant nach außen offen ist.

## Für die Verwaltung

Einrichten, Bearbeiter-Gruppen und Palette: [Einrichten](einrichten.md).
