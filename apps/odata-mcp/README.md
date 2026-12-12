# OData als MCP-Werkzeuge (`odata-mcp`)

RFC-0150, Stufe 1 (nur lesend). Eine Instanz = ein OData-Dienst (V2 oder V4) hinter der
Destination `odata`.

## Was die App tut

- **Metadaten lesen:** Die Mandanten-Administration liest auf der Seite der App `$metadata`
  als sie selbst (Accept XML). Bei V2 kommen die Annotationsmodelle des Gateways aus dem
  Katalog dazu (`…_VAN`); der Dienst selbst gewinnt bei Widerspruch.
- **Freigeben (default deny):** Je Entitätsmenge *Suchen* und/oder *Einzeln lesen*, die Felder,
  die Spalten der Suche (Vorschlag aus `UI.LineItem`, sonst Schlüssel + Titel + 5 beschriftete
  Felder), Navigationen für `$expand` (eine Ebene) und lesende Funktionen. Ändernde Operationen
  zeigt die Seite, gibt sie aber erst mit Stufe 2 frei.
- **Werkzeuge:** `<menge>_search`, `<menge>_get`, `<funktion>` (D4: ohne Präfix, einstellbar).
  Filter als Liste `{field, op, value}`, nie OData-Syntax; die App schreibt sie typgeprüft im
  V2- oder V4-Dialekt. Grenzen: `top` ≤ 200, Texte in der Suche ab 1000 Zeichen sichtbar
  gekürzt, Antwort ≤ 256 KB, 30 s je SAP-Aufruf. Keine SAP-Adressen im Ergebnis.
- **Als die Person:** Die MCP-Tür (`/mcp`) bekommt die Person vom MCP-Gateway (Verfahren I).
  Die App kopiert `X-OAAP-User-Assertion` auf den Destination-Aufruf (Form A); connect stellt
  das Zertifikat für `sap_user` aus. Kein technischer Benutzer, kein Cookie, kein `$batch`.
- **Prüfspur:** `/data/calls.jsonl` je Aufruf: Werkzeug, Person (Kennung), Status, Dauer. Keine
  Feldwerte.

## Aufbau

| Datei | Rolle |
|---|---|
| `odata_mcp/model.py` | `$metadata` V2/V4 → ein normalisiertes Modell (§3) |
| `odata_mcp/curation.py` | Freigabedatei, Vorschlag, Formular |
| `odata_mcp/tools.py` | Werkzeuge bauen und aufrufen, Filter, Grenzen, Fehler als Sätze |
| `odata_mcp/literals.py` | Werte → OData-Literale je Dialekt |
| `odata_mcp/fetch.py` | `$metadata` und V2-Annotationsmodelle holen |
| `odata_mcp/mcp.py` | JSON-RPC ohne Sitzung |
| `odata_mcp/ports.py` | die drei Anschlüsse (Aufrufer, Backend, Ablage) + Attrappen |
| `oaap_adapter.py` | der OAAP-Anschluss (Kopfzeilen, Destination, `/data`) |
| `app.py` | Seiten, Tür, Gesundheit |

Der Kern (`odata_mcp/`) importiert nichts aus OAAP (§5). Ein Standalone- oder BTP-Anschluss
wäre eine weitere Datei neben `oaap_adapter.py`.

## Einrichten

```
oaap app install <oaap-apps> --path apps/odata-mcp --name <name> --tenant <t>
oaap destination bind <instanz> <destination> --as odata --propagate
oaap app config set <instanz> ODATA_SERVICE_PATH=/sap/opu/odata/sap/APL_LOG_MANAGEMENT_SRV/ ODATA_CLIENT=001
```

Danach die App öffnen, **Metadaten lesen**, freigeben, im MCP-Gateway die Quelle in eine Sicht
aufnehmen.

## Tests

```
py -3 test_core.py     # Kern gegen Attrappen (ODATA_REAL_DIR=<ordner> parst echte $metadata)
py -3 test_app.py      # App mit gefälschter Destination, Ende zu Ende
```
