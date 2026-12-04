# Kampagnen

Eine **Kampagne** bündelt Links, die zusammengehören – etwa alle Plakate,
Posts und Newsletter eines Festes. So sehen Sie nicht nur, wie oft *ein* Link
aufgerufen wurde, sondern wie die ganze Kampagne läuft und welcher Kanal am
meisten bringt.

## Verschachteln

Kampagnen lassen sich in bis zu vier Ebenen ordnen:

```
Sommerfest 2027
├── Plakate
│   ├── Innenstadt
│   └── Schulen
├── Instagram
└── Newsletter
```

Die Zahlen einer Kampagne zählen immer **alle Ebenen darunter** mit: Die
Aufrufe von „Sommerfest 2027“ enthalten die Plakate, Instagram und den
Newsletter.

## Anlegen

Unter **Kampagnen** → „Neue Kampagne“: Titel, wozu sie gehört (leer = oberste
Ebene), auf Wunsch Beginn, Ende und eine Beschreibung. Der **Kurzname**
entsteht aus dem Titel (`sommerfest-2027`) und bleibt danach fest – unter
diesem Namen finden Programme und die Plattform die Kampagne wieder.

Jede angemeldete Person darf Kampagnen anlegen. Ändern, archivieren und
löschen darf, wer sie angelegt hat, und die Verwaltung.

## Links zuordnen

Beim Anlegen oder Bearbeiten eines Links wählen Sie **Kampagne** und
**Kanal** (Webseite, Soziale Medien, Druck, E-Mail/Newsletter, Messenger,
Sonstiges). Auf der Seite einer Kampagne legt „Neuer Link in dieser
Kampagne“ einen Link mit der Kampagne schon vorgewählt an.

Ein Link gehört zu höchstens einer Kampagne. Auch andere Personen können ihre
Links einer Kampagne zuordnen – ihre Klicks zählen mit, Titel und Ziel ihrer
Links sehen aber nur sie selbst.

## Zahlen

Die Seite einer Kampagne zeigt für die letzten 30 Tage:

- Aufrufe je Tag,
- Aufrufe je **Kanal** – was bringt mehr, das Plakat oder der Post?
- Aufrufe je Unterkampagne,
- Geräte und Herkunft,
- die eigenen Links mit ihren Aufrufen.

Gezählt werden Aufrufe, bei denen der Link seinen Zweck erfüllt hat
(weitergeleitet, Pixel geladen, heruntergeladen). Personen werden dabei nicht
erfasst. Areas mit der Speichertiefe „nur Zähler“ tragen nur zu den
Zugriffen gesamt bei.

Führt ein Link, den die Plattform angelegt hat, auf eine Seite des eigenen
Mandanten, hängt der Wegweiser `utm_campaign` (und den Kanal als
`utm_source`) an. Wie viele dort angekommen sind und wie viele länger
blieben, zeigt dann das Portal des Mandanten (seit 0.9).

## Archivieren und löschen

Eine abgeschlossene Kampagne **archivieren** Sie: Sie verschwindet aus der
Auswahl für neue Links, ihre Zahlen bleiben. **Löschen** geht nur, solange
eine Kampagne weder Unterkampagnen noch Links hat.
