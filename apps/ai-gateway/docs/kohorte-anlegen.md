# Eine Kohorte für eine Schulung anlegen

Eine Kohorte sind viele Schlüssel auf einmal – je Teilnehmer einer, alle mit demselben Ende.

1. Öffne den Reiter **Kohorten**.
2. Trage einen Namen für die Kohorte ein, zum Beispiel `kurs-2026-11`, und das Datum, bis zu
   dem die Schlüssel gelten.
3. Füge die **Teilnehmer** ein, eine Zeile je Person – direkt aus Excel oder einer Liste.
   Erste Spalte: der Name. Eine Nummer in der zweiten Spalte gilt als Kennung; sonst wird
   fortlaufend gezählt.
   **Ohne Namen:** Lass die Liste leer und gib Präfix und Bereich an, zum Beispiel `TN`
   von 0 bis 20 – das ergibt TN00 bis TN20.
4. Optional: Projekt, Kostenstelle, Budget je Teilnehmer, Ampel und erlaubte Modellnamen.
   **Gleichzeitige Anfragen je Teilnehmer** steht auf 2: So kann niemand die Quelle allein
   füllen. Eine weitere Anfrage wartet kurz auf einen freien Platz, bevor sie abgewiesen wird.
5. Klicke auf **Schlüssel erzeugen**.

Zurück kommt dieselbe Tabelle mit einer Spalte für den Schlüssel – als Text zum
Zurückkopieren, als CSV-Datei und als **ZIP**. **Nur dieses eine Mal.**

Das ZIP enthält eine Übersicht aller Schlüssel (für Excel), im Ordner `teilnehmer` je
Teilnehmer eine Datei mit seinem Schlüssel, der Adresse und den Modellen – die verteilst du –
und im Ordner `vorlagen` die Einstellungen für VS Code.

## Copilot in Eclipse (Ollama-Adresse)

Jede Teilnehmer-Datei nennt auch eine **Ollama-Adresse** (`https://…/ollama/<schlüssel>`).
Die tragen Teilnehmer in Eclipse unter Copilot → Model Management → Ollama ein, genau so.
Nur an einem internen Knoten, dessen Zertifikat Eclipse nicht traut, `https://` durch `http://`
ersetzen. Sie gilt nur, solange die Kohorte **höchstens noch 24 Stunden** läuft: Lege die
Kohorte bis zum ersten Kurstag an und verlängere sie jeden Morgen bis heute.

## Verlängern oder beenden

Klicke in der Liste auf die Kohorte. Dort kannst du **verlängern** (auch abgelaufene Schlüssel
gelten danach wieder) oder **alle widerrufen**. Einen einzelnen Teilnehmer widerrufst du, indem
du auf seine Kennung klickst.

Der Name einer Zeile wird zum „Verantwortlichen“ des Schlüssels und steht in der Auswertung.
Wer das nicht möchte, fügt Kürzel ein.
