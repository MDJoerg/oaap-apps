# Prozesse

Ein **Prozess** legt fest, welche Schritte ein Vorgang durchläuft: Aufgaben mit ihren
Feldern, Entscheidungen mit Optionen und wer was tut. Er wird als **BPMN-Modell**
gezeichnet, zum Beispiel mit dem Camunda Modeler oder auf bpmn.io, und auf der Seite
**Prozesse** hochgeladen.

Die Plattform ist dabei eine **Leitplanke**. Sie prüft Pflichtfelder und wer einen
Schritt abschließen darf. Wo das Modell keine Regel hat, entscheidet die Leitung des
Vorgangs und schreibt die Begründung dazu.

## Einen Vorgang mit Prozess anlegen

Unter **Neuer Vorgang** einen Prozess wählen. Der Vorgang steht dann an der ersten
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
| Bearbeitende des Bereichs, die zugewiesene Person | Aufgaben erledigen |
| die Leitung: die verantwortliche Person, sonst die Bearbeitenden des Bereichs | Entscheidungen ohne Regel treffen, Felder mit Grund berichtigen |
| Mandanten-Administrator | Prozesse hochladen; leitet jeden Vorgang |

Zurzeit gilt jede Rolle aus dem Modell für alle Bearbeitenden des Bereichs. Rollen nach
Standort oder Abteilung folgen.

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
| Aufgabe | `oaap:writes`, `oaap:requires` | Felder des Formulars, Pflichtfelder (Namen mit Leerzeichen getrennt) |
| Aufgabe | `oaap:prompt` | Hinweis für die Bearbeitenden |
| Aufgabe | `oaap:deadline` | Frist als ISO-Dauer, z. B. `P2D` (wird angezeigt, wirkt später) |
| Entscheidung (exklusives Gateway) | `oaap:question` | die Frage an die Leitung |
| Entscheidung | `oaap:rule` | z. B. `betrag > 5000 and land = "DE"`; wahr führt zum Ausgang `ja`, falsch zu `nein` |
| Ausgang einer Entscheidung | `oaap:option` | der Name der Option |

Erlaubt sind Start, Ende, Benutzeraufgabe, exklusives Gateway, Grenzereignis mit
Zeitgeber und Bahnen. Das Hochladen lehnt alles andere ab und nennt jedes Element,
auch Sackgassen und Verzweigungen ohne Gateway.
