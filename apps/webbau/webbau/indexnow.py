"""IndexNow: Suchmaschinen beim Veröffentlichen Bescheid geben (I-84, webbau 0.6.0).

Wer es im Reiter „Sichtbarkeit“ einschaltet, bekommt einen Schlüssel; die App legt
ihn als /<schlüssel>.txt neben die Seiten und meldet nach jedem Veröffentlichen
die geänderten Adressen an api.indexnow.org (Bing, Yandex, Seznam, Naver u. a.
teilen sich die Meldung; Google nimmt nicht teil). Gesendet wird nur die Liste der
Adressen -- kein Inhalt. Das Senden läuft im Hintergrund und hält das Veröffentlichen
nie auf; das Ergebnis steht in /data/indexnow.json und im Editor.

Nur Standardbibliothek.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

ENDPOINT = os.environ.get("WEBBAU_INDEXNOW_URL") or "https://api.indexnow.org/indexnow"
MAX_URLS = 1000
SAYS = {200: "angenommen", 202: "angenommen, Schlüssel wird noch geprüft",
        400: "Anfrage abgelehnt", 403: "Schlüssel nicht gefunden – ist die Seite öffentlich erreichbar?",
        422: "Adressen passen nicht zur Seite", 429: "zu viele Meldungen – später noch einmal"}


class Pinger:
    def __init__(self, status_path, endpoint=ENDPOINT):
        self.path, self.endpoint = status_path, endpoint

    def status(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _write(self, st):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def body(self, site_url, key, urls):
        host = urlparse(site_url).hostname or ""
        return {"host": host, "key": key, "keyLocation": f"{site_url.rstrip('/')}/{key}.txt",
                "urlList": list(urls)[:MAX_URLS]}

    def send(self, site_url, key, urls):
        """Meldet synchron; gibt den Status zurück und legt ihn ab."""
        b = self.body(site_url, key, urls)
        st = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "count": len(b["urlList"])}
        try:
            r = urllib.request.Request(self.endpoint, data=json.dumps(b).encode("utf-8"), method="POST",
                                       headers={"Content-Type": "application/json; charset=utf-8",
                                                "User-Agent": "webbau-indexnow"})
            with urllib.request.urlopen(r, timeout=15) as resp:
                st["code"] = resp.status
        except urllib.error.HTTPError as e:
            st["code"] = e.code
        except (OSError, ValueError) as e:
            st["code"] = 0
            st["says"] = "nicht erreichbar (" + type(e).__name__ + ")"
        st["ok"] = st["code"] in (200, 202)
        st.setdefault("says", SAYS.get(st["code"], f"Antwort {st['code']}"))
        print(f"IndexNow: {st['count']} Adresse(n), {st['says']}", flush=True)
        try:
            self._write(st)
        except OSError:
            pass
        return st

    def later(self, site_url, key, urls):
        if not urls or not site_url.startswith("https://"):
            return None
        t = threading.Thread(target=self.send, args=(site_url, key, list(urls)), daemon=True)
        t.start()
        return t
