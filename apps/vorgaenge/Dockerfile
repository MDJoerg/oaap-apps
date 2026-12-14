# Build laeuft auf dem Zielknoten (ADR-0005: amd64 und arm64) -- deshalb
# ein Multi-Arch-Basisimage. Nur Standardbibliothek; SQLite ist dabei.
FROM python:3.13-slim

# Debians Sicherheitskorrekturen beim Bau einspielen (RFC-0071 §16): Das offizielle
# Basis-Abbild erscheint oft erst Tage nach Debians Korrektur neu. Mit dieser Zeile
# heilt "Neu bauen" solche Meldungen; der Knoten erkennt sie und baut ohne
# Zwischenspeicher (ab Plattform 0.1.252).
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade \
    && rm -rf /var/lib/apt/lists/*

# Fester numerischer Benutzer: die Plattform macht die deklarierten
# Mounts fuer genau diese UID beschreibbar (Contract-Garantie 4).
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin vorgaenge

WORKDIR /srv
# ACHTUNG: Jedes neue Modul muss hier stehen (einzeln, nicht COPY .).
# 0.21.0: gates.py ist die Kopie aus oaap-reference (RFC-0135)
# 0.26.0: prozess.py liest BPMN-Modelle (RFC-0152)
# 0.28.0: einheiten.py (Rollen nach Einheit) und twin.py (Kopie aus raci)
COPY app.py store.py authz_client.py mcp_door.py gates.py desk.py prozess.py einheiten.py twin.py /srv/
COPY appframe/ /srv/appframe/
COPY views/ /srv/views/
# 0.7.0: Markdown, Mermaid, SVG -- Kopie aus lib/mdview (check-shared.py)
COPY static/ /srv/static/

USER 10001
EXPOSE 8000
ENV PYTHONUNBUFFERED=1
CMD ["python3", "/srv/app.py"]
