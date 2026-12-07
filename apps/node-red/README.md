# node-red — Node-RED als OAAP-App

RFC-0146 Stufe 1 (`oaap-spec/rfcs/RFC-0146-node-red-as-a-core-component.md`).

- `nr/Dockerfile` — `nodered/node-red:5.0.10`, dazu exakt
  `passport-openidconnect@0.1.2` und `@flowfuse/node-red-dashboard@1.39.0`;
  eigene Gesundheitsprüfung (F5).
- `nr/settings.js` — Editor unter `/editor` (F2), Anmeldung über den Realm,
  Bearbeiter-Gruppen (D2), Exec aus und Function ohne fremde Module (D4),
  Palette nach `OAAP_NR_PALETTE` (D3), Projekte an (D6), Sitzung 8 h.
- `nr/oaap-setup/` — Plugin `@oaap/node-red-setup`: die Einrichtungstür
  `/oaap/setup` (RFC-0104, Art `editors`) und die prüfbare Logik
  (`config.js`, `door.js`). Tests: `cd nr/oaap-setup && node --test`.
- `docs/` — Hilfe für Menschen und Verwaltung.

Noch nicht in diesem Paket: Plattform-Knoten `@oaap/node-red-*` (Stufe 2),
Projekt-Remote mit Deploy-Schlüssel und Test → Produktion (Stufe 3),
öffentliches Dashboard und Zielliste (Stufe 4).
