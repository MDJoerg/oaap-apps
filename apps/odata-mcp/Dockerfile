# Build läuft auf dem Zielknoten (ADR-0005: amd64 und arm64). Nur Standardbibliothek.
FROM python:3.13-slim

# Debians Sicherheitskorrekturen beim Bau einspielen (RFC-0071 §16).
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade \
    && rm -rf /var/lib/apt/lists/*

# Fester numerischer Benutzer: die Plattform macht /data für genau diese UID beschreibbar.
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin odatamcp

WORKDIR /srv
# Jedes neue Modul muss hier stehen (einzeln aufgezählt, nicht COPY .).
COPY app.py oaap_adapter.py /srv/
COPY odata_mcp/ /srv/odata_mcp/
COPY appframe/ /srv/appframe/

USER 10001
EXPOSE 8000
ENV PYTHONUNBUFFERED=1
CMD ["python3", "/srv/app.py"]
