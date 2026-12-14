# Webbaukasten

Mit dem Webbaukasten baut die Administration des Mandanten eine Vereins- oder Betriebsseite,
ohne zu programmieren.

## Schnellstart mit einer Vorlage

Beim ersten Öffnen fragt ein Assistent drei Dinge:

1. **Thema:** Verein, Handwerk und Betrieb, Praxis und Kanzlei, Gastronomie oder
   Veranstaltung. Sie bekommen alle passenden Unterseiten mit Beispieltexten.
2. **Stil:** Klar, Warm, Kräftig oder Elegant. Die kleinen Bilder zeigen Ihre echte Startseite
   im jeweiligen Stil.
3. **Name, Ort, Logo und Farben.** Laden Sie ein Logo hoch, schlagen wir passende Farben vor.

Danach ändern Sie nur noch, was nicht stimmt: Texte anklicken, Fotos einsetzen, Bausteine
entfernen oder ergänzen. Die Ampel unter **Seite** zeigt, wo noch Beispielangaben stehen
(„Musterstraße“, „Vorname Nachname“). Unter **Design** wechseln Sie den Stil jederzeit oder
beginnen mit einer anderen Vorlage neu – Ihr bisheriger Entwurf kommt mit ↶ zurück, und
öffentlich ändert sich erst etwas, wenn Sie veröffentlichen.

## So geht es

1. Öffnen Sie die App. Links steht die Palette, rechts Ihre Seite, so wie Besucher sie sehen.
2. **Texte** klicken Sie an und tippen los. Gespeichert wird von selbst.
3. **Bausteine** ziehen Sie aus der Palette an die gewünschte Stelle, oder Sie klicken sie an,
   dann kommen sie ans Ende. Fahren Sie über einen Baustein, erscheinen oben rechts die Knöpfe
   zum Verschieben, Verdoppeln und Entfernen. Unter **Ansicht ▾** wählen Sie, wie der Baustein
   aussieht (zum Beispiel Kopf groß, geteilt oder mittig) und welchen Hintergrund er hat.
   Neu sind Angebote, Bildergalerie, Fragen, Preise, Zeiten, Zahlen, Stimmen und Neuigkeiten.
4. **Bilder** klicken Sie an: ersetzen, beschreiben oder entfernen. Große Fotos werden vor dem
   Hochladen verkleinert.
5. Unter **Design** legen Sie Name, Stil, Farben, Schrift und Logo einmal für alle Seiten fest.
6. Unter **Seite** stehen die Beschreibung für Suchmaschinen und eine Ampel: Rot muss nicht,
   sollte aber vor dem Veröffentlichen grün werden.
7. **Veröffentlichen** macht den Stand für alle sichtbar. Bis dahin sieht niemand Ihre Änderungen.

Impressum und Datenschutz gibt es immer; sie stehen in jeder Fußzeile.

## Gefunden werden (Reiter „Sichtbarkeit“)

Hier legen Sie fest, wer Ihre Seite finden und lesen darf. Alles gilt ab dem nächsten
**Veröffentlichen** und lässt sich mit ↶ zurücknehmen.

- **Suchmaschinen:** Solange die Seite im Aufbau ist, schalten Sie den Haken aus – dann bitten
  wir Google, Bing und alle anderen, die Seite nicht aufzunehmen.
- **KI-Assistenten** wie ChatGPT, Claude, Perplexity oder Gemini: „Ja, gern“ (sie dürfen
  die Seite lesen und daraus lernen), „Nur für Antworten“ (sie dürfen Fragen mit einem Link
  auf Ihre Seite beantworten, aber nicht daraus lernen) oder „Nein“. Seriöse Dienste halten
  sich daran; ein Schloss ist das nicht. (Ein Schloss gibt es am Tor der Plattform: Ihre
  Betreuung kann KI-Abrufer dort ganz abweisen.) Für KI-Assistenten liegt außerdem eine kurze
  Übersicht unter `/llms.txt`: wer Sie sind, welche Seiten es gibt, die nächsten Termine,
  der Kontakt.
- **Bild für geteilte Links:** So erscheint ein Link auf Ihre Seite in WhatsApp, Signal,
  LinkedIn oder Mastodon. Ohne eigenes Bild nehmen wir das erste Bild der Seite oder das Logo.
  Ein eigenes Bild schneiden wir passend zu (1200 × 630).
- **Sofort Bescheid geben (IndexNow):** Nach jedem Veröffentlichen melden wir Bing, Yandex,
  Seznam und anderen, welche Seiten neu oder geändert sind – nur die Adressen. Google nimmt
  daran nicht teil.
- **Für Fortgeschrittene:** Bestätigungscodes für die Google Search Console und die Bing
  Webmaster Tools. Dort sehen Sie, wie oft Ihre Seite gefunden wird.

## Abonnieren: Neuigkeiten und Termine

Wer Ihre Seite verfolgen will, muss nicht ständig nachsehen:

- **Termine im Kalender:** Unter jedem Termine-Baustein steht „Termine im Kalender
  abonnieren“. Ein Klick trägt alle Ihre Termine in den Kalender von Handy oder Rechner ein
  (Apple, Outlook, Thunderbird; bei Google Kalender die Adresse unter „Per URL hinzufügen“
  einfügen). Neue und geänderte Termine kommen nach dem Veröffentlichen von selbst nach, je nach
  Kalender nach einigen Stunden. Steht eine Uhrzeit dabei, planen wir zwei Stunden ein; ohne
  Uhrzeit wird es ein ganztägiger Termin.
- **Neuigkeiten als Feed:** Ihre Neuigkeiten stehen auch unter `/feed.xml` (RSS). Feed-Leser
  und viele Vereins-Apps finden ihn von selbst, sobald man Ihre Adresse eingibt.

Beides schreiben wir bei jedem **Veröffentlichen** neu; Sie müssen nichts einstellen.

## Redaktion: Test und Produktiv (für Betreuer)

Normalerweise ist der Webbaukasten Editor und Webseite in einem. Wer Seiten für andere pflegt
oder erst prüfen will, bevor Besucher etwas sehen, kann ihn in zwei Rollen aufteilen:

- Eine **Redaktion**: Hier wird bearbeitet. Sie zeigt selbst keine Webseite.
- Eine oder zwei **Ausgaben**: Sie zeigen die Seite. Eine **Test-Ausgabe** ist nie in
  Suchmaschinen, trägt oben das Band „Testfassung – nicht öffentlich“, und ihr Formular
  verschickt nichts. Die **Produktiv-Ausgabe** ist die echte Seite.

So kommen beide zusammen: Der Mandant der Ausgabe stellt im Portal unter **Schnittstellen** ein
Abo für die Redaktion aus und gibt es als **Kopplung** weiter. Der Mandant der Redaktion fügt die
Kopplung unter **Destinationen** → „Destination aus Kopplung“ ein und bindet sie an die
Redaktion. Den Schlüssel sieht dabei niemand; zurückziehen kann ihn jederzeit der Mandant der
Ausgabe.

In der Redaktion wählen Sie im Reiter **Ziele** die Test- und die Produktiv-Ausgabe. Dann:

1. **„Auf Test veröffentlichen“** – die Test-Seite zeigt den Entwurf.
2. Ansehen, prüfen, ändern, wieder auf Test.
3. **„Auf Produktiv übernehmen“** – genau die Fassung, die auf Test steht, geht auf die echte
   Seite. Was sich nicht geändert hat, wird nicht noch einmal übertragen.

Nachrichten aus dem Kontaktformular und Stimmen bleiben beim Mandanten der Ausgabe. Die Stimmen
geben Sie trotzdem in der Redaktion frei (Reiter „Stimmen“). Will eine Ausgabe wieder selbst
bearbeiten, stellt ihre Betreuung die Betriebsart auf „single“: die zuletzt angenommene Fassung
wird ihr Entwurf.

## Rückgängig und frühere Fassungen

- **↶** (oder Strg+Z) nimmt die letzte Änderung zurück, **↷** (oder Strg+Y) bringt sie wieder.
  Fahren Sie mit der Maus über den Knopf, steht dort, was zurückgenommen wird. Das gilt auch
  für Änderungen, die ein Assistent im Chat gemacht hat.
- Unter **Fassungen** stehen die letzten 20 Veröffentlichungen. „In den Entwurf holen“ lädt
  eine davon in den Editor; öffentlich wird sie erst, wenn Sie wieder veröffentlichen. Passt
  sie doch nicht, holt ↶ Ihren vorigen Entwurf zurück.

## Kontaktformular

Ziehen Sie den Baustein **Kontaktformular** auf eine Seite. Besucher geben Name, E-Mail,
optional Telefon und ihre Nachricht ein. Jede Nachricht wird ein **Vorgang** in der App
„Vorgänge“ – in dem Eingang, den Sie im Baustein auswählen. Wer den Eingang betreut, sieht
die Nachricht in seiner Arbeitsliste und antwortet dem Besucher per E-Mail.

- Den Text auf dem Knopf und den Dank nach dem Senden ändern Sie direkt im Baustein.
- Ist die App „Vorgänge“ gerade nicht erreichbar, geht keine Nachricht verloren: Sie wartet
  und wird nachgereicht. Der Baustein zeigt im Editor, wie viele warten.
- Nennen Sie das Formular in Ihrer Datenschutzerklärung; die Ampel erinnert daran.
- Gegen Werbung und Programme ist das Formular gebremst: ein unsichtbares Köderfeld, wenige
  Nachrichten je Absender, höchstens drei Links.

## Prozessformular

Der Baustein **Prozessformular** startet einen Prozess der App „Vorgänge“, etwa „Angebot
anfragen“ mit Name, Budget und Standort. Welche Felder er hat, legt der Prozess fest, nicht
die Seite.

- Im Baustein wählen Sie den Prozess (angeboten werden die mit einem Startformular für
  Webseiten) und den Eingang, in dem der Vorgang beginnt. Im Editor sehen Sie die Felder.
- Beim **Veröffentlichen** holt die Seite die aktuelle Feldliste. Ändert sich der Prozess
  später, zeigt die Ampel gelb: bitte neu veröffentlichen (die alte Fassung wird noch 30
  Tage angenommen).
- Was ein Besucher abschickt, wird ein Vorgang, in dem der Prozess mit diesen Angaben
  beginnt. Lehnt der Prozess es ab, kommt es als Vorgang ohne Prozess an; ist die App
  „Vorgänge“ nicht erreichbar, wartet es und wird nachgereicht.
- Zustimmung, Köderfeld und Bremse wie beim Kontaktformular; nennen Sie das Formular in der
  Datenschutzerklärung.

## Stimmen und Sterne

Im Baustein **Stimmen** zeigen Sie, was andere über Sie sagen – auf Wunsch mit 1 bis 5
Sternen (Auswahl über dem Text).

Setzen Sie im Baustein den Haken **„Besucher dürfen eine eigene Stimme abgeben“**, steht
darunter der Knopf „Eigene Stimme abgeben“. Besucher schreiben Namen, auf Wunsch wer sie sind
und wie viele Sterne, dazu ein paar Sätze. Eine E-Mail-Adresse fragen wir nicht ab.

- Nichts erscheint von selbst. Jede neue Stimme wird ein **Vorgang** (im Eingang, den Sie im
  Baustein wählen) und wartet im Reiter **Stimmen** – die Zahl am Reiter zeigt, wie viele.
- **Freigeben** setzt die Stimme in den Baustein; sichtbar wird sie mit dem nächsten
  **Veröffentlichen**. Mit ↶ nehmen Sie das zurück. **Ablehnen** löscht sie.
- Den Vorgang schließen Sie danach in der App „Vorgänge“.
- Nennen Sie die Stimmen in Ihrer Datenschutzerklärung; die Ampel erinnert daran.
- Links in einer Stimme nehmen wir nicht an; gegen Programme gelten dieselben Bremsen wie beim
  Kontaktformular.

## Termine und Stimmen aus dem Chat

Unter **Assistenten** im Portal gibt es die Karte „Termine der Webseite“. Sie richtet einen
Assistenten im Chat ein, der die Termine zeigt und – wenn Sie es einzeln anhaken – einträgt,
ändert, entfernt und die Seite veröffentlicht. Jede Änderung bestätigen Sie im Chat. Auch hier
gilt: Besucher sehen Änderungen erst nach dem Veröffentlichen.

Derselbe Assistent zeigt auch die **Stimmen**, die auf Freigabe warten, und sagt zu jeder, ob
etwas dagegen spricht. Freigeben und Ablehnen haken Sie auf der Karte einzeln an; im Chat
bestätigen Sie jede Stimme für sich. Eine im Chat freigegebene Stimme nehmen Sie im Editor mit
↶ zurück. Haben Sie die Karte schon früher eingerichtet, richten Sie sie noch einmal ein, um
die neuen Haken zu setzen.
