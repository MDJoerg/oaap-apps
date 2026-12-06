# Multi-Arch-Basisimage (ADR-0005), nur Standardbibliothek.
FROM python:3.13-slim

# Debians Sicherheitskorrekturen beim Bau einspielen (RFC-0071 §16).
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade \
    && rm -rf /var/lib/apt/lists/*

# Fester numerischer Benutzer: die Plattform macht /data für diese UID beschreibbar.
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin sortiment

WORKDIR /srv
# ACHTUNG: Jedes neue Modul muss hier stehen.
COPY app.py articles.py twinv1.py /srv/
COPY appframe/ /srv/appframe/
COPY mcpdoor/ /srv/mcpdoor/

USER 10001
EXPOSE 8000
ENV PYTHONUNBUFFERED=1
CMD ["python3", "/srv/app.py"]
