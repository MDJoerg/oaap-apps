# Prozesse

Ein **Prozess** legt fest, welche Schritte ein Vorgang durchläuft: Aufgaben mit ihren
Feldern, Entscheidungen mit Optionen und wer was tut. Er wird als **BPMN-Modell**
gezeichnet, zum Beispiel mit dem Camunda Modeler oder auf bpmn.io, und auf der Seite
**Prozesse** hochgeladen.

Die Plattform ist dabei eine **Leitplanke**. Sie prüft Pflichtfelder und wer einen
Schritt abschließen darf. Wo das Modell keine Regel hat, entscheidet die Leitung des
Vorgangs und schreibt die Begründung dazu.

## Einen Vorgang mit Prozess anlegen

Unter **Neuer Vorgang** oben einen Prozess wählen; eine Art („Fehler“, „Idee“ …) braucht
es dann nicht. Heißen zwei Prozesse gleich, steht ihre Kennung dahinter. Der Vorgang steht dann an der ersten
Aufgabe. Im Überblick sehen die Bearbeitenden:

- den **Schritt**, an dem der Vorgang steht, und seine Rolle;
- das **Formular** des Schritts: Felder mit `*` sind Pflicht zum Abschließen;
  „Nur speichern“ hält den Stand fest, ohne weiterzugehen;
- den **Kontext**: alle Felder des Vorgangs, so weit sie schon gefüllt sind.

Jede Änderung eines Felds steht im Reiter **Intern** mit altem und neuem Wert.

## Im Chat

Dasselbe Formular gibt es im Chat. Fragen Sie zum Beispiel „Was ist bei V-2026-0042
zu tun?“: Der Assistent zeigt den Schritt als Formular, mit denselben Feldern und
Pflichtsternen. Abschließen, Nur speichern und Entscheiden gehen auch dort; der Chat
fragt vorher nach Ihrer Zustimmung. Sie können die Werte auch einfach nennen
(„Kunde Müller, Betrag 8000“); der Assistent trägt nur ein, was Sie sagen, und
nennt, was zum Abschließen noch fehlt.

## Wer was darf

| Wer | darf |
| --- | --- |
| die Halter der Rolle (siehe unten), sonst die Bearbeitenden des Bereichs; die zugewiesene Person | Aufgaben erledigen |
| die Leitung: die verantwortliche Person, sonst die Bearbeitenden des Bereichs | Entscheidungen ohne Regel treffen, Felder mit Grund berichtigen |
| Mandanten-Administrator | Prozesse hochladen, Einheiten und Halter pflegen; leitet jeden Vorgang |

## Rollen nach Einheit

Eine Rolle im Modell, etwa `angebotspruefung`, kann je **Einheit** (Standort, Abteilung …)
von jemand anderem gehalten werden. Auf der Seite **Rollen** legt der
Mandanten-Administrator die Einheiten als Baum an (Kürzel wie `HH`, `HH-VT`, mit oberer
Einheit) und trägt ein, wer welche Rolle wo hält: eine Person oder einen Bereich (dann
dessen Zuständige).

Hat eine Aufgabe im Modell `oaap:unitField`, sucht der Vorgang beim Erreichen des Schritts
die Halter so:

1. an der Einheit aus diesem Feld,
2. sonst an der oberen Einheit, und so fort bis oben,
3. sonst bei den Bearbeitenden des Bereichs des Vorgangs,
4. sonst wartet der Schritt; die Seite zeigt es in Rot.

Der Weg steht am Schritt und im Verlauf, zum Beispiel „angebotspruefung für HH-VT:
HH-VT: nicht besetzt → HH: Bereich Vertrieb HH“. Die Halter sehen den Vorgang dann in
ihrer Liste und erledigen den Schritt; die Bearbeitenden des Bereichs nicht mehr. Ändern
sich Einheiten oder Halter, drückt die Leitung **Zuordnung neu prüfen**. Ein Feld vom Typ
`unit` ist im Formular eine Auswahl der Einheiten.

Die Einheiten liegen im Zwilling des Mandanten und sind dort auch für andere Apps lesbar.

## Startformular auf der Webseite

Ein Prozess kann auf einer Webseite beginnen, die mit dem **Webbaukasten** gebaut ist.
Dafür steht am Start im Modell `oaap:public="true"` und, welche Felder das Formular hat:
`oaap:writes` (und die Pflichtfelder in `oaap:requires`). Die Seite des Prozesses zeigt
dann „Startformular für Webseiten: ja“.

Im Webbaukasten wählt die Administration im Baustein **Prozessformular** den Prozess. Beim
Veröffentlichen holt die Seite die Felder (ein Feld vom Typ `unit` als Auswahl der
Einheiten); das Modell selbst sieht sie nie. Was ein Besucher abschickt, wird ein Vorgang:
der Prozess beginnt mit den Feldern aus dem Formular, Regeln danach laufen sofort, und der
erste Schritt findet seine Halter wie oben. Im Verlauf steht „Startformular der Webseite“.

Kommt eine neue Version des Prozesses, nimmt der Vorgang Formulare der alten noch 30 Tage
an; der Webbaukasten zeigt gelb, bis neu veröffentlicht ist. Lehnt der Prozess ein
Formular ab, geht es als Vorgang ohne Prozess mit allen Angaben in den Eingang – verloren
geht nichts.

## Parallele Wege, Fristen und Warten

Ein **paralleles Gateway** (die Raute mit dem Plus) teilt den Vorgang: alle Wege laufen
gleichzeitig, jeder Schritt hat sein eigenes Formular im Vorgang. Ein zweites paralleles
Gateway führt sie wieder zusammen, sobald jeder Weg angekommen ist. Die Ausgänge eines
parallelen Gateways haben keine `oaap:option`.

- **Frist** (`oaap:deadline` an einer Aufgabe, z. B. `P2D`): ist sie um, steht im Verlauf
  „Frist überschritten“, der Vorgang zeigt sie rot, und die Prozessansicht zählt ihn als
  überfällig. Der Schritt bleibt offen.
- **Grenzereignis mit Zeitgeber** an einer Aufgabe: unterbrechend bricht es die Aufgabe ab
  und geht seinen Weg (z. B. zu einer Eskalation an die Leitung); nicht unterbrechend
  (`cancelActivity="false"`) öffnet es einen Weg dazu, und die Aufgabe läuft weiter.
- **Warten** (Zwischenereignis mit Zeitgeber): der Vorgang wartet, bis die Zeit um ist.

Die Zeit prüft die App jede Minute.

## Wiedervorlage und Statusnotiz

Die Leitung eines Vorgangs setzt im Vorgang eine **Wiedervorlage** mit Datum und Hinweis.
An dem Tag steht der Vorgang in der Liste unter „Wiedervorlage fällig“ und in der
Prozessansicht.

Steht am Prozess `oaap:statusEvery` (z. B. `P7D`, mindestens `PT1H`), bekommt die
meldende Person in diesem Abstand eine **Statusnotiz** im Vorgang. Der Text kommt aus
`oaap:statusText` am Prozess; `{schritt}` wird dort der Name des jetzigen Schritts. Die
Leitung kann für einen Vorgang einen eigenen Text setzen.

## Die Prozessansicht

Die Seite eines Prozesses zeigt je Version den Ablauf als Bild, mit der Zahl offener
Vorgänge an jedem Schritt (rot, wenn einer überfällig ist), und eine Tabelle: offen,
überfällig, ohne Halter. Ein Klick auf einen Schritt listet seine Vorgänge – nur die, die
man sehen darf; die übrigen werden gezählt. Das Bild entsteht aus den Diagramm-Angaben,
die der BPMN-Modellierer mitspeichert; ein Modell ohne sie zeigt nur die Tabelle.

## Kind-Vorgänge

Ein **Aufruf** (im Modellierer: Aufrufaktivität) gibt einen Teil der Arbeit an einen
anderen Bereich ab. Erreicht der Vorgang ihn, entsteht ein **Kind-Vorgang** im Bereich, den
der Aufruf nennt – mit eigenem Prozess oder ohne. Er bekommt die Felder, die der Aufruf
übergibt, und im Text, woher er kommt. Der Bereich des ursprünglichen Vorgangs liest mit.

Der ursprüngliche Vorgang wartet. Ist das Kind beantwortet oder geschlossen, kommen sein
Abschlusstext und die vereinbarten Felder zurück, und es geht weiter. Ein beantwortetes
Kind schließt sich dabei selbst: es hat keine meldende Person, die eine Antwort annimmt.
Nach außen, also zur meldenden Person, spricht nur die Leitung des ursprünglichen
Vorgangs. Endet er vorher, steht das im Kind; es läuft weiter.

## Dienste

Eine **Service-Aufgabe** ruft einen Dienst, zum Beispiel einen Flow. Welchen, sagt eine
**Destination**, die die Verwaltung des Mandanten dieser Vorgänge-Instanz zuordnet; die
Anmeldedaten bleiben bei der Plattform. Der Takt ruft den Dienst innerhalb einer Minute.
Antwortet er nicht oder falsch, versucht er es nach 1, 5 und 30 Minuten noch einmal. Danach
steht der Schritt als gescheitert im Vorgang, und die Leitung entscheidet: **Erneut
versuchen** oder **ohne den Dienst weiter** (mit Grund; fehlende Felder kann sie danach
berichtigen).

## Starten ohne Person

- **Mit Zeitgeber:** Der Start im Modell trägt einen Zeitgeber, z. B. jeden Tag um 7 Uhr
  (`R/2026-01-05T06:00:00Z/P1D`, Zeit in UTC) oder einmal an einem Zeitpunkt. Der Vorgang
  entsteht im Bereich des Starts; gemeldet hat ihn „Zeitgeber“. Höchstens einer je Stunde;
  war die App aus, wird ein verpasster Lauf nicht nachgeholt. Es startet immer die neueste
  Version.
- **Mit Nachricht:** Eine Lieferung durch ein Tor der Plattform startet den Prozess, dessen
  Kennung so heißt wie der Prozess des Tors. Die Felder des Tors, die der Start nennt,
  stehen gleich im Kontext; fehlt ein Pflichtfeld, lehnt das Tor die Lieferung ab.

## Versionen

Jedes Hochladen ist eine neue Version, die sich nicht mehr ändert. Neue Vorgänge nehmen
die neueste Version, laufende bleiben auf ihrer. Für eine neue Version beim Hochladen
dieselbe Kennung angeben.

## Was im Modell stehen kann

Die OAAP-Angaben stehen im Namensraum `xmlns:oaap="urn:oaap:bpmn:1"`.

| Wo | Angabe | Bedeutung |
| --- | --- | --- |
| Prozess, unter `extensionElements` | `<oaap:field name= type= label= description= max= choices=/>` | ein Feld des Kontexts; Typen `text`, `number`, `date`, `timestamp`, `yesno`, `choice` (Auswahl mit Leerzeichen getrennt), `person`, `unit` |
| Aufgabe oder Bahn (Lane) | `oaap:role` | wer den Schritt tut; steht nichts an der Aufgabe, gilt die Rolle ihrer Bahn |
| Aufgabe | `oaap:unitField` | das Feld (Typ `unit`), dessen Einheit die Halter der Rolle bestimmt |
| Aufgabe | `oaap:writes`, `oaap:requires` | Felder des Formulars, Pflichtfelder (Namen mit Leerzeichen getrennt) |
| Start | `oaap:public="true"` mit `oaap:writes`, `oaap:requires` | Startformular für Webseiten (Baustein „Prozessformular“ im Webbaukasten) |
| Aufgabe | `oaap:prompt` | Hinweis für die Bearbeitenden |
| Aufgabe | `oaap:deadline` | Frist als ISO-Dauer, z. B. `P2D`; überschritten wird sie gemeldet |
| Prozess | `oaap:statusEvery`, `oaap:statusText` | Statusnotiz an die meldende Person, z. B. alle `P7D`; `{schritt}` im Text |
| Entscheidung (exklusives Gateway) | `oaap:question` | die Frage an die Leitung |
| Entscheidung | `oaap:rule` | z. B. `betrag > 5000 and land = "DE"`; wahr führt zum Ausgang `ja`, falsch zu `nein` |
| Ausgang einer Entscheidung | `oaap:option` | der Name der Option |
| Aufruf (`callActivity`) | `calledElement`, `oaap:queue`, `oaap:title`, `oaap:passes`, `oaap:returns` | Prozess des Kind-Vorgangs (leer = ohne), sein Bereich, sein Betreff, übergebene und zurückkommende Felder |
| Service-Aufgabe | `oaap:destination`, `oaap:path`, `oaap:reads`, `oaap:writes` | Name der Destination, Pfad darunter, gesendete und aus der Antwort geschriebene Felder |
| Start mit Zeitgeber | `timeCycle` oder `timeDate`, `oaap:queue`, `oaap:title` | wann, in welchem Bereich, mit welchem Betreff |
| Start mit Nachricht | `messageEventDefinition`, `oaap:writes`, `oaap:requires` | Felder aus der Lieferung des Tors |

Erlaubt sind Start (auch mit Zeitgeber oder Nachricht), Ende, Benutzeraufgabe,
Service-Aufgabe, Aufruf, exklusives und paralleles Gateway, Grenzereignis mit Zeitgeber an
einer Aufgabe, Zwischenereignis mit Zeitgeber (Warten) und Bahnen. Das Hochladen lehnt alles andere ab und nennt jedes Element,
auch Sackgassen und Verzweigungen ohne Gateway.
