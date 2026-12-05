# portainer — Werkzeug des Betreibers für Gast-Stacks

Portainer CE 2.45.4 als OAAP-Paket (RFC-0122 §8, D16: nur die Community
Edition). Wrapped, ein Container, Daten im Volume `data` (`/data`).

| Punkt | Wie |
| --- | --- |
| Docker-Socket | `services.portainer.docker_socket: true` (Laufzeit 2.46, Manifest 0.26); nur mit Profil `stacks` und `--confirm-docker-socket` an der Kommandozeile; nie für eine Probe |
| Ältere Knoten | `must_understand: [docker_socket]` — ein Knoten vor 0.1.442 lehnt das Paket ab, statt es ohne Socket und mit offenen Routen zu installieren |
| Tür | die Plattform schreibt jede Route auf `server_admin` um (§5.3); nie `public` |
| Erster Admin | `--admin-password-file` aus `PORTAINER_ADMIN_PASSWORD` (erzeugt) — kein Einrichtungsfenster (Stufe 0, M1) |
| Ports | keiner veröffentlicht; https und Tunnel nur auf 127.0.0.1 im Container |
| Telemetrie | `oaap stacks portainer connect` schaltet sie aus |
| Abbild | `FROM portainer/portainer-ce:2.45.4`; busybox (statisch) nur für den Einstiegsschritt unter `/oaap` |

Installieren und verbinden:

```
sudo oaap node add-profile stacks
sudo oaap app install portainer --name portainer --confirm-docker-socket
sudo oaap stacks portainer connect portainer
```

Nicht in 0.1.0: Anmeldung über den Anmeldedienst (OAuth, Stufe 0 M11 gemessen),
ein vorhandenes Portainer anmelden (Stufe 4), Sicherung (Stufe 2).
