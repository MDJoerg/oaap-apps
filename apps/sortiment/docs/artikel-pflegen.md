# Artikel pflegen

## Einen Artikel anlegen

1. **Neuer Artikel** wählen.
2. Eine **Kennung** vergeben (klein geschrieben, z. B. `raum`). Sie bleibt.
3. Titel, Beschreibung und **Bestellbar unter** ausfüllen. „Konto (Wurzel)“
   heißt: direkt unter dem Konto eines Kunden.
4. Die **Felder** eintragen, eine Zeile je Feld:

   ```
   nummer|Raumnummer|text|ja|fixed|nein
   name|Bezeichnung|text|nein|free|nein
   ```

   Die Spalten sind: Kennung, Bezeichnung, Typ (`text`, `email`, `int`,
   `date`, `choice=a,b`), Pflicht, Änderung (`free` frei änderbar,
   `by_article` nur über einen Artikel, `fixed` gar nicht), eindeutig im Konto.
5. **Als Entwurf speichern**, dann auf der Seite des Artikels **Freigeben**.

## Ansprechpartner

Ein Artikel mit dem Haken **Ansprechpartner** legt beim Bestellen eine Person
an, lädt sie per E-Mail ein und macht sie für den Knoten zuständig, unter dem
sie bestellt wurde. Er braucht die Felder `name` und `email`. Ein Feld
`rolle` mit `responsible` oder `account_admin` legt die Rolle fest.

## Ändern

**Neue Version** legt einen Entwurf an, der mit Freigeben die alte Version
ablöst. Felder, die schon im Zwilling stehen, bleiben dort erhalten, auch
wenn eine neue Version sie nicht mehr zeigt.
