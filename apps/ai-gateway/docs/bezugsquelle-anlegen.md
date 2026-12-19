# Eine Bezugsquelle anlegen

Eine Bezugsquelle ist der Dienst, der am Ende antwortet: ein eigenes Ollama, ein Rechner mit
Grafikkarte hinter einem VPN, oder ein Anbieter wie Groq oder Anthropic.

1. Öffne den Reiter **Bezugsquellen**.
2. Trage unter **Bezugsquelle anlegen** einen kurzen **Namen** ein, zum Beispiel `groq`.
3. Trage die **Adresse** bis `/v1` ein, zum Beispiel `https://api.groq.com/openai/v1`.
4. Wähle die **Ampel**: Was kann mit den Daten dort geschehen? Ohne Angabe gilt rot.
5. Trage die **Zugangsdaten** (den API-Key des Anbieters) ein, falls nötig.
6. Klicke auf **Anlegen**.

Zugangsdaten werden verschlüsselt gespeichert und **nie wieder angezeigt**. Ändern kannst du
sie jederzeit, indem du neue einträgst.

## KI-Punkte festlegen

Auf der Seite einer Quelle steht die Karte **KI-Punkte**. Dort trägst du ein, was eine Nutzung
dieser Quelle **wiegt**: Punkte je 1.000 Token Eingabe und je 1.000 Token Ausgabe. Das ist eine
Umrechnungseinheit, die du festlegst, **kein Geld**. Ein Beispiel: ein kleines eigenes Modell
mit 1 und 2, ein großes fremdes mit 20 und 60. So sehen alle, dass das große Modell mehr wiegt.

- Klicke auf **Satz speichern**. Der Satz gilt ab dem nächsten Aufruf; frühere Aufrufe behalten
  ihren.
- Beide Felder leer heißt: kein Satz. Diese Aufrufe zählen dann „ohne Punkte“.
- 0 heißt: kostet nichts. Auch das ist eine Auskunft.
- Die Ampel bleibt davon unberührt.

## Prüfen, ob die Quelle antwortet

Klicke in der Liste auf den Namen und dann auf **Testen**. Das Gateway fragt die Modellliste
ab – erreichbar? Anmeldung gültig? Von dort führt **Modellnamen daraus anlegen** direkt zu den
Modellen dieser Quelle.

## Eine Quelle über die Plattform

Hat der Betreiber dieser Instanz Ziele zugeordnet (zum Beispiel einen Rechner hinter einem
VPN), stehen sie unter **Aus Destinationen der Plattform**. Die Plattform meldet sich dort an;
hier sind keine Zugangsdaten nötig.
