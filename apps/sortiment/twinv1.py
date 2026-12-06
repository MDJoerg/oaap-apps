"""Kleiner Client für die Tür /twin/v1 des Zwillings (oaap.data.twin 0.24) --
nur Standardbibliothek. Seit 0.24 darf eine App-Instanz dort für die Typen
ihres Manifests schreiben: Upsert über den eigenen Schlüssel, Status und
Sammelschreiben unter einer Kennung (RFC-0123 §7.2). Lesen konnte sie dort
schon immer.

Dieselbe Datei liegt in sortiment und bestand; eine Änderung gehört in beide.
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

TWIN_URL = os.environ.get("OAAP_TWIN_URL", "").rstrip("/")   # endet auf /twin
PLATFORM_KEY = os.environ.get("OAAP_PLATFORM_KEY", "")


class TwinError(Exception):
    """status 0: der Zwilling wurde gar nicht erreicht."""

    def __init__(self, status, detail):
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail

    def sentence(self):
        try:
            return json.loads(self.detail).get("error") or str(self.detail)
        except (ValueError, AttributeError):
            return str(self.detail)[:300]


def configured():
    return bool(TWIN_URL and PLATFORM_KEY)


def call(method, path, body=None, params=None, timeout=20):
    if not configured():
        raise TwinError(0, "diese Instanz hat keinen Zugang zum Zwilling")
    url = TWIN_URL + "/v1" + path
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {PLATFORM_KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raise TwinError(exc.code, exc.read().decode("utf-8", "replace")) from None
    except urllib.error.URLError as exc:
        raise TwinError(0, str(exc.reason)) from None


def batch(batch_id, operations):
    return call("POST", "/batch", {"id": batch_id, "operations": operations})


def objects(type_key, fields=(), where=(), limit=500):
    """Alle Objekte eines Typs (Seite für Seite)."""
    out, cursor = [], None
    while True:
        params = {"type": type_key, "limit": limit}
        if fields:
            params["fields"] = ",".join(fields)
        if where:
            params["where"] = list(where)
        if cursor:
            params["cursor"] = cursor
        page = call("GET", "/objects", params=params) or {}
        out += page.get("objects") or []
        cursor = page.get("next")
        if not cursor:
            return out


def obj(oid):
    return call("GET", "/objects/" + urllib.parse.quote(bare(oid)))


def by_key(key):
    return call("GET", "/objects/by-key/" + key)


def graph(oid, depth=1, direction="in", relations=(), types=()):
    params = {"depth": depth, "direction": direction}
    if relations:
        params["relations"] = ",".join(relations)
    if types:
        params["types"] = ",".join(types)
    return call("GET", f"/objects/{urllib.parse.quote(bare(oid))}/graph", params=params)


def status(oid, to, reason=""):
    return call("POST", f"/objects/{urllib.parse.quote(bare(oid))}/status",
                {"to": to, "reason": reason})


def bare(oid):
    return str(oid or "").rsplit(":", 1)[-1]


def urn(oid):
    return "urn:oaap:obj:" + bare(oid)


def attrs(o, group):
    """{key: value} einer Gruppe in der Form von /twin/v1."""
    return ((o.get("groups") or {}).get(group) or {}).get("attributes") or {}


def relations(o, group):
    return ((o.get("groups") or {}).get(group) or {}).get("relations") or []
