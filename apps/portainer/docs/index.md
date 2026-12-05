# Portainer (Gast-Stacks) – Überblick

Portainer ist das Werkzeug, mit dem Sie als Betreiber **fremde
Compose-Stacks** auf diesem Knoten selbst pflegen: anlegen, aus Git
ausrollen, Variablen setzen, anhalten, aktualisieren. OAAP bringt Portainer
als Paket mit, pflegt aber die Stacks darin **nicht**. Das ist der
Unterschied zu einer OAAP-App: Für einen Gast-Stack sind Sie zuständig.

## Was OAAP drumherum tut

- **Übernehmen:** Unter *Gast-Stacks* im Portal (`/stacks`) geben Sie einen
  Stack genau einem Mandanten.
- **Freigeben:** Ein Dienst des Stacks bekommt einen Namen unter der Adresse
  des Mandanten, ein Zertifikat und die Anmeldung des Mandanten.
- **Lesen:** Ist Portainer verbunden, zeigt die Seite je Stack, was Portainer
  weiß: seine Nummer, Git und Commit, die **Namen** der Variablen. Werte
  zeigt OAAP nie.

## Wer hineinkommt

Portainer hält den Docker-Socket. Wer Portainer bedient, ist **Root auf dem
Knoten**. Darum:

- Installieren geht nur mit dem Profil `stacks` und nur an der Maschine:
  `sudo oaap app install portainer --name portainer --confirm-docker-socket`
- Die Adresse von Portainer ist nur für den **server_admin** offen, gleich
  was im Manifest steht. Danach fragt Portainer selbst nach seinem Admin.

## Erste Schritte

1. `sudo oaap node add-profile stacks`
2. `sudo oaap app install portainer --name portainer --confirm-docker-socket`
3. `sudo oaap stacks portainer connect portainer` – erzeugt das Kennwort
   des lokalen Admins `admin`, falls leer, schaltet Portainers Telemetrie
   aus und macht OAAP zum Leser.
4. Kennwort anzeigen, an der Maschine: `sudo oaap stacks portainer password`
   – danach in Portainer ändern, wenn Sie mögen. OAAP liest weiter mit
   seinem eigenen Zugangs-Token.

## Grenzen dieser Version

- Anmeldung in Portainer über den Anmeldedienst (OAuth) ist noch nicht
  eingerichtet: Es gilt der lokale Admin.
- Ein schon vorhandenes Portainer anmelden kommt in Stufe 4.
- Sicherung der Volumes eines Gast-Stacks kommt in Stufe 2.
