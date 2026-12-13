"""Die Redaktion (RFC-0151, Betriebsart `office`): Ziele und der Weg zu einer Ausgabe.

Eine Ausgabe erreicht die Redaktion nur über eine Destination, die ihr Mandant an die
Instanz gebunden hat (Familie `ausgabe`, `any: true`). Die Plattform setzt dafür
`OAAP_DESTINATION_<NAME>_URL` und ergänzt den Schlüssel; die Redaktion sieht ihn nie (D3).

Ziele: `test` und `production`, je der Name einer gebundenen Destination oder leer.
`/data/targets.json` merkt sich die Wahl und was zuletzt wohin ging.
"""
import hashlib
import json
import os
import re
import urllib.error
import urllib.request

from . import model

PREFIX, SUFFIX = "OAAP_DESTINATION_", "_URL"
ROLES = ("test", "production")
ROLE_LABEL = {"test": "Test", "production": "Produktiv"}
NAME_RE = re.compile(r"^[A-Z0-9_]{1,64}$")


def destinations(env=None):
    """{NAME: url} aller gebundenen http-Destinationen dieser Instanz."""
    env = os.environ if env is None else env
    return {k[len(PREFIX):-len(SUFFIX)]: v for k, v in env.items()
            if k.startswith(PREFIX) and k.endswith(SUFFIX) and v.startswith(("http://", "https://"))}


def label(name):
    return name.lower().replace("_", "-") if name else ""


def files_of(folder):
    """[{path, sha256, size}] aller Dateien unter `folder`, Pfade mit /."""
    out = []
    for base, _dirs, names in os.walk(folder):
        for n in sorted(names):
            full = os.path.join(base, n)
            with open(full, "rb") as f:
                data = f.read()
            rel = os.path.relpath(full, folder).replace(os.sep, "/")
            out.append({"path": rel, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)})
    return sorted(out, key=lambda x: x["path"])


class Office:
    def __init__(self, data_dir, env=None):
        self.path = os.path.join(data_dir, "targets.json")
        self.env = env

    # ------------------------------------------------------------- Ziele
    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                t = json.load(f)
        except (OSError, ValueError):
            t = {}
        t.setdefault("test", "")
        t.setdefault("production", "")
        t.setdefault("live", {})
        return t

    def save(self, t):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(t, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def set_targets(self, test, production):
        avail = destinations(self.env)
        test, production = str(test or ""), str(production or "")
        for v in (test, production):
            if v and (not NAME_RE.match(v) or v not in avail):
                raise model.OpError(f"Die Destination „{label(v)}“ ist an diese Redaktion nicht gebunden.")
        if test and test == production:
            raise model.OpError("Test und Produktiv brauchen zwei verschiedene Ausgaben.")
        t = self.load()
        if t["test"] != test:
            t["live"].pop("test", None)
        if t["production"] != production:
            t["live"].pop("production", None)
        t.update(test=test, production=production)
        self.save(t)
        return t

    def first_role(self):
        """Wohin „Veröffentlichen“ geht: Test, wenn es eines gibt (D5), sonst Produktiv."""
        t = self.load()
        return "test" if t["test"] else "production" if t["production"] else ""

    def mark_live(self, role, version, at, by, url):
        t = self.load()
        t["live"][role] = {"version": version, "at": at, "by": by, "url": url}
        self.save(t)

    def live_versions(self):
        return {x.get("version") for x in self.load()["live"].values() if x.get("version")}

    # ------------------------------------------------------- zur Ausgabe
    def _url(self, role, path):
        name = self.load()[role]
        base = destinations(self.env).get(name)
        if not base:
            raise model.OpError(f"Kein Ziel „{ROLE_LABEL[role]}“ – im Reiter „Ziele“ wählen.")
        return base.rstrip("/") + "/_ausgabe/v1" + path

    def call(self, role, method, path, body=None, data=None, timeout=20):
        url = self._url(role, path)
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif data is not None:
            headers["Content-Type"] = "application/octet-stream"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        who = f"Ausgabe {ROLE_LABEL[role]}"
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read() or b"{}").get("error") or ""
            except ValueError:
                err = ""
            if e.code in (401, 403) and not err:
                err = "nimmt den Schlüssel nicht an (Abo entfernt oder abgelaufen?)"
            raise model.OpError(f"{who}: {err or 'Fehler'} ({e.code}).")
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise model.OpError(f"{who} ist nicht erreichbar ({type(e).__name__}).")

    def status(self, role):
        return self.call(role, "GET", "/status")

    def ship(self, role, folder, version, office_name):
        """Plan, fehlende Dateien, Aktivieren. Gibt den Stand der Ausgabe zurück."""
        files = files_of(folder)
        missing = set(self.call(role, "POST", "/plan", {"version": version, "role": role, "office": office_name,
                                                        "files": files}).get("missing") or [])
        sent = 0
        for f in files:
            if f["sha256"] in missing:
                with open(os.path.join(folder, *f["path"].split("/")), "rb") as fh:
                    self.call(role, "PUT", "/blob/" + f["sha256"], data=fh.read(), timeout=120)
                missing.discard(f["sha256"])
                sent += 1
        st = self.call(role, "POST", "/activate", {"version": version}, timeout=60)
        st["sent"] = sent
        st["total"] = len(files)
        return st


class RemoteVoices:
    """Die Stimmen warten bei der Produktiv-Ausgabe (RFC-0151 §8); dieselbe Schnittstelle
    wie forms.Voices, damit Editor und MCP-Tür nichts davon merken."""

    ID_RE = re.compile(r"^[0-9a-f]{12}$")

    def __init__(self, office):
        self.office = office

    def all(self):
        if not self.office.load()["production"]:
            return []
        try:
            v = self.office.call("production", "GET", "/voices", timeout=5).get("voices")
        except model.OpError as e:
            print(f"Stimmen: {e}", flush=True)
            return []
        return v if isinstance(v, list) else []

    def take(self, vid):
        if not self.ID_RE.match(str(vid or "")) or not self.office.load()["production"]:
            return None
        return self.office.call("production", "POST", f"/voices/{vid}/take", {}).get("voice")

    def put_back(self, item):
        self.office.call("production", "POST", "/voices/put-back", {"voice": item})

    def counts(self):
        out = {}
        for x in self.all():
            out[x.get("block")] = out.get(x.get("block"), 0) + 1
        return out
