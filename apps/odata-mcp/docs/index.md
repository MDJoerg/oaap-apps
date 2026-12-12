# OData als MCP-Werkzeuge

Diese App macht aus **einem** OData-Dienst eines SAP-Systems Werkzeuge für Assistenten.
Eine Instanz gehört zu genau einem Dienst (V2 oder V4).

## Einrichten

1. Instanz anlegen und die Destination `odata` **mit Weitergabe der Person** binden.
2. In der Instanz `ODATA_SERVICE_PATH` setzen, z. B.
   `/sap/opu/odata/sap/APL_LOG_MANAGEMENT_SRV/`, bei Bedarf `ODATA_CLIENT`.
3. Die App öffnen und **Metadaten lesen**. Das geschieht als Sie selbst: Ihr SAP-Benutzer
   braucht Leserecht auf den Dienst.

## Freigeben

- Zu Beginn ist **nichts** freigegeben.
- Je Entitätsmenge: **Suchen** und/oder **Einzeln lesen** anhaken, Felder wählen, die
  Spalten der Suche festlegen. Vorschläge kommen aus den Annotationen (`UI.LineItem`).
  Hat ein Codefeld einen Text (etwa `Status` → `StatusText`), kommt der Text mit dem Code
  mit, ohne eigenen Haken.
- Freigeben kann nur ein Konto mit der Rolle `admin`. Es liest die Metadaten als die Person,
  braucht also einen SAP-Benutzer (`sap_user`).
- Lesende Funktionen lassen sich einzeln freigeben. Ändernde Operationen kommen später.
- **Freigabe speichern.** Unter **Werkzeuge** steht, wie das MCP-Gateway sie sieht.
- Im MCP-Gateway die Quelle in eine Sicht aufnehmen und die Werkzeuge dort freigeben.

## Wer was sieht

Jeder Aufruf geht als die aufrufende Person ins SAP. Es gelten ihre SAP-Berechtigungen.
Eine Person ohne zugeordneten SAP-Benutzer bekommt eine Ablehnung als Antwort.

## Wenn sich der Dienst ändert

Nach erneutem **Metadaten lesen** zeigt die Seite, ob sich der Dienst geändert hat.
Werkzeuge, deren Felder fehlen, sind aus, bis die Freigabe neu gespeichert ist.
