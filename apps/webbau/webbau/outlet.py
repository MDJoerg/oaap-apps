"""Die Ausgabe (RFC-0151, Betriebsart `outlet`): nimmt an, was eine Redaktion veröffentlicht.

Drei Schritte, angestoßen von der Redaktion über `/_ausgabe/v1` (ein App-Client-Schlüssel,
die Plattform prüft ihn, die App sieht `X-OAAP-User = api:<instanz>.<abo>`):

  plan      {version, role, office, files: [{path, sha256, size}]} -> welche Prüfsummen fehlen
  blob      eine Datei je Prüfsumme, nur solche aus dem Plan
  activate  baut daraus einen neuen Ordner, prüft jede Datei, tauscht ihn in einem Zug aus

Geprüft wird hier, nicht bei der Plattform (RFC-0151 F4): nur bekannte Dateinamen, Grenzen
(D9), Bilder am Inhalt, HTML ohne Skript (D10) -- erlaubt ist allein strukturierte Daten
(`<script type="application/ld+json">`), die der Browser nie ausführt.
"""
import hashlib
import html.parser
import json
import os
import re
import shutil
import time

from . import model

MAX_FILES = 300
MAX_TOTAL = 60 * 1024 * 1024
MAX_FILE = 4 * 1024 * 1024
PLAN_TTL = 30 * 60
ROLES = ("test", "production")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
VERSION_RE = re.compile(r"^\d{8}-\d{6}(?:-\d{1,3})?$")
FIXED = {"sitemap.xml", "robots.txt", "llms.txt", "feed.xml", "termine.ics", "published.json"}
KEY_RE = re.compile(r"^[0-9a-f]{32}\.txt$")
RESERVED = {"edit", "img", "healthz", "mcp"}       # Adressen, die die App selbst bedient
BAD_TAGS = {"iframe", "object", "embed", "base", "frame", "frameset", "applet"}
URL_ATTRS = {"href", "src", "action", "formaction", "srcset", "poster", "data", "xlink:href"}


class Refused(Exception):
    """Ein Satz für die Redaktion; nichts wurde geändert."""


def path_ok(path):
    """Nur die Dateien, die das Veröffentlichen schreibt (RFC-0151 §5)."""
    if not isinstance(path, str) or len(path) > 200 or "\\" in path or path.startswith("/"):
        return False
    parts = path.split("/")
    if len(parts) == 1:
        return path == "index.html" or path in FIXED or bool(KEY_RE.match(path))
    if len(parts) == 2 and parts[1] == "index.html":
        return bool(model.SLUG_RE.match(parts[0])) and parts[0] not in RESERVED
    if len(parts) == 2 and parts[0] == "img":
        return bool(model.IMG_RE.match(parts[1]))
    return False


class _Scan(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.bad = ""

    def handle_starttag(self, tag, attrs):
        if self.bad:
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script":
            if set(a) != {"type"} or a["type"].strip().lower() != "application/ld+json":
                self.bad = "ein Skript"
            return
        if tag in BAD_TAGS:
            self.bad = f"ein <{tag}>"
            return
        for k, v in a.items():
            if k.startswith("on"):
                self.bad = f"ein Ereignis-Attribut ({k})"
                return
            if k in URL_ATTRS and re.sub(r"[\s\x00-\x1f]+", "", v).lower().startswith(("javascript:", "vbscript:")):
                self.bad = "ein javascript:-Link"
                return

    handle_startendtag = handle_starttag


def script_free(data):
    """'' wenn das HTML kein ausführbares Skript bringt (D10), sonst was gefunden wurde."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "kein UTF-8"
    s = _Scan()
    s.feed(text)
    s.close()
    return s.bad


def sniff(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


class Outlet:
    def __init__(self, data_dir):
        self.root = data_dir
        self.dir = os.path.join(data_dir, "outlet")

    def _p(self, *parts):
        return os.path.join(self.dir, *parts)

    def _read(self, name, default=None):
        try:
            with open(self._p(name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    def _write(self, name, obj):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self._p(name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, self._p(name))

    def state(self):
        """Was live ist: {version, at, role, office, files, bytes} oder {}."""
        return self._read("state.json", {}) or {}

    def role(self):
        return self.state().get("role") or ""

    # ------------------------------------------------------------- Plan
    def plan(self, body, now=None):
        now = now or time.time()
        if not isinstance(body, dict):
            raise Refused("Plan erwartet.")
        version, role = str(body.get("version") or ""), body.get("role")
        if not VERSION_RE.match(version):
            raise Refused("Unbekannte Fassung.")
        if role not in ROLES:
            raise Refused("Rolle ist test oder production.")
        office = " ".join(str(body.get("office") or "").split())[:80]
        files = body.get("files")
        if not isinstance(files, list) or not files:
            raise Refused("Keine Dateien.")
        if len(files) > MAX_FILES:
            raise Refused(f"Zu viele Dateien (höchstens {MAX_FILES}).")
        seen, total, clean = set(), 0, []
        for f in files:
            if not isinstance(f, dict):
                raise Refused("Datei erwartet.")
            path, sha, size = f.get("path"), str(f.get("sha256") or ""), f.get("size")
            if not path_ok(path):
                raise Refused(f"Diese Datei nimmt die Ausgabe nicht an: {str(path)[:80]}")
            if path in seen:
                raise Refused(f"Doppelt: {path}")
            if not SHA_RE.match(sha) or not isinstance(size, int) or not 0 <= size <= MAX_FILE:
                raise Refused(f"Prüfsumme oder Größe von {path} passt nicht (höchstens {MAX_FILE // 1048576} MB).")
            seen.add(path)
            total += size
            clean.append({"path": path, "sha256": sha, "size": size})
        if total > MAX_TOTAL:
            raise Refused(f"Zu groß (höchstens {MAX_TOTAL // 1048576} MB).")
        if "index.html" not in seen or "published.json" not in seen:
            raise Refused("Startseite oder Modell fehlt.")
        self._write("plan.json", {"version": version, "role": role, "office": office, "files": clean,
                                  "at": now})
        return {"missing": sorted({f["sha256"] for f in clean if not os.path.exists(self._p("blobs", f["sha256"]))})}

    def _plan(self, now=None):
        pl = self._read("plan.json")
        if not pl or (now or time.time()) - pl.get("at", 0) > PLAN_TTL:
            raise Refused("Kein offener Plan (oder älter als 30 Minuten) – bitte neu veröffentlichen.")
        return pl

    def size_of(self, sha):
        """Die Größe, die der Plan für diese Prüfsumme nennt (None = nicht im Plan)."""
        pl = self._plan()
        return next((f["size"] for f in pl["files"] if f["sha256"] == sha), None)

    def put_blob(self, sha, data):
        if not SHA_RE.match(sha or ""):
            raise Refused("Unbekannte Prüfsumme.")
        if self.size_of(sha) is None:
            raise Refused("Diese Datei steht nicht im Plan.")
        if hashlib.sha256(data).hexdigest() != sha:
            raise Refused("Prüfsumme stimmt nicht – die Datei kam nicht vollständig an.")
        os.makedirs(self._p("blobs"), exist_ok=True)
        tmp = self._p("blobs", sha + ".tmp")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, self._p("blobs", sha))

    # --------------------------------------------------------- Aktivieren
    def activate(self, version, now=None):
        now = now or time.time()
        pl = self._plan(now)
        if pl["version"] != version:
            raise Refused("Der offene Plan gehört zu einer anderen Fassung.")
        blobs = {}
        for f in pl["files"]:
            try:
                with open(self._p("blobs", f["sha256"]), "rb") as fh:
                    data = fh.read()
            except OSError:
                raise Refused(f"Es fehlt noch: {f['path']}")
            if len(data) != f["size"]:
                raise Refused(f"Größe stimmt nicht: {f['path']}")
            path = f["path"]
            if path.endswith(".html"):
                why = script_free(data)
                if why:
                    raise Refused(f"{path} enthält {why} – die Ausgabe nimmt kein Skript an.")
            elif path.startswith("img/"):
                ext = sniff(data)
                if not ext or not path.endswith("." + ext):
                    raise Refused(f"{path} ist kein Bild der angegebenen Art.")
            elif path == "published.json":
                try:
                    m = json.loads(data)
                except ValueError:
                    raise Refused("Das Modell ist kein JSON.")
                if not isinstance(m, dict) or not isinstance(m.get("pages"), list) \
                        or not isinstance(m.get("design"), dict):
                    raise Refused("Das Modell hat keine Seiten.")
            blobs[path] = data
        new, live, old = (os.path.join(self.root, n) for n in ("public.new", "public", "public.old"))
        shutil.rmtree(new, ignore_errors=True)
        os.makedirs(os.path.join(new, "img"))
        for path, data in blobs.items():
            if path == "published.json":
                continue
            target = os.path.join(new, *path.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as fh:
                fh.write(data)
        tmp = os.path.join(self.root, "published.json.tmp")
        with open(tmp, "wb") as fh:
            fh.write(blobs["published.json"])
        shutil.rmtree(old, ignore_errors=True)
        if os.path.isdir(live):
            os.rename(live, old)
        os.rename(new, live)
        os.replace(tmp, os.path.join(self.root, "published.json"))
        shutil.rmtree(old, ignore_errors=True)
        at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        st = {"version": version, "role": pl["role"], "office": pl["office"], "at": at,
              "files": len(blobs), "bytes": sum(len(d) for d in blobs.values())}
        self._write("state.json", st)
        keep = {f["sha256"] for f in pl["files"]}
        for n in os.listdir(self._p("blobs")):
            if n not in keep:
                os.remove(self._p("blobs", n))
        os.remove(self._p("plan.json"))
        return st
