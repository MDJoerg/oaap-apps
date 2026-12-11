# Build läuft auf dem Zielknoten (ADR-0005: amd64 und arm64) — deshalb
# ein Multi-Arch-Basisimage. Nur Standardbibliothek: Das Gateway reicht
# HTTP an OpenAI-kompatible Endpunkte weiter und führt eine SQLite-Datei;
# beides kann Python von Haus aus. Kein fremder Code heißt auch: Die
# Zusage „in keinem Protokoll stehen Prompts" (Spec §6) ist an diesem
# Baum vollständig nachprüfbar.
FROM python:3.13-slim

# Debians Sicherheitskorrekturen beim Bau einspielen (RFC-0071 §16): Das offizielle
# Basis-Abbild erscheint oft erst Tage nach Debians Korrektur neu. Mit dieser Zeile
# heilt "Neu bauen" solche Meldungen; der Knoten erkennt sie und baut ohne
# Zwischenspeicher (ab Plattform 0.1.252).
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade \
    && rm -rf /var/lib/apt/lists/*

# Fester numerischer Benutzer: die Plattform macht die deklarierten
# Mounts für genau diese UID beschreibbar (Contract-Garantie 4).
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin aigw

WORKDIR /srv
# ACHTUNG: Jedes neue Modul muss hier stehen, sonst startet der Container
# nicht (die Datei wird einzeln aufgezählt, nicht per COPY . kopiert).
COPY app.py store.py supply.py relay.py catalog.py vault.py report.py charts.py dash.py cohort.py assets.py setupdoor.py props.py templates.py parallel.py ollamaprobe.py ollamadoor.py /srv/
# Die Vorlagen für Clients sind Daten (RFC-0106 §3.2).
COPY templates/ /srv/templates/
# Die gemeinsamen Bücher der Gateways (RFC-0065 Stufe 0). Eine Kopie von
# oaap-apps/lib/gwcore — geändert wird dort, check-shared.py gleicht ab.
COPY gwcore/ /srv/gwcore/
# Rahmen und MCP-Tür der Plattform-Apps (RFC-0118). Kopien aus oaap-apps/lib.
COPY appframe/ /srv/appframe/
COPY mcpdoor/ /srv/mcpdoor/

USER 10001
EXPOSE 8000
ENV PYTHONUNBUFFERED=1
CMD ["python3", "/srv/app.py"]
