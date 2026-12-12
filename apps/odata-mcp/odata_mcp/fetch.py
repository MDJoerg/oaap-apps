"""Read `$metadata` and, for V2, the gateway's annotation models (RFC-0150 §3.2, §3.3).

    model, notes = load(backend, caller, service_path, client, language)

Runs as the CALLER (the administrator on the curation page), never as a technical
user. `notes` are sentences for the page (e.g. "catalog not readable: inline only").
"""
import json
import re
from urllib.parse import quote

from . import model as modelmod
from .ports import BackendUnavailable

CATALOG = "/sap/opu/odata/IWFND/CATALOGSERVICE;v=2"
LIMIT = 8 * 1024 * 1024
NAME_RE = re.compile(r"^[A-Za-z0-9_/]{1,60}$")


class FetchError(Exception):
    """The text is a sentence for the page."""


def _q(client, language, extra=""):
    parts = [p for p in (extra,
                         f"sap-client={quote(client, safe='')}" if client else "",
                         f"sap-language={quote(language, safe='')}" if language else "") if p]
    return ("?" + "&".join(parts)) if parts else ""


def _get(backend, caller, path, accept):
    try:
        r = backend.request(caller, "GET", path, {"Accept": accept})
    except BackendUnavailable as e:
        raise FetchError(str(e)) from None
    if len(r.body or b"") > LIMIT:
        raise FetchError("The document is larger than 8 MB.")
    return r


def service_name(service_path):
    """'/sap/opu/odata/sap/APL_LOG_MANAGEMENT_SRV/' → 'APL_LOG_MANAGEMENT_SRV' (V2 only)."""
    seg = [s for s in (service_path or "").split("/") if s]
    if len(seg) >= 5 and seg[:3] == ["sap", "opu", "odata"]:
        return seg[4].split(";", 1)[0].upper()
    return ""


def load(backend, caller, service_path, client="", language=""):
    base = (service_path or "").rstrip("/") + "/"
    r = _get(backend, caller, base + "$metadata" + _q(client, language), "application/xml")
    if r.status != 200:
        from .tools import sap_error
        raise FetchError("$metadata: " + sap_error(r))
    xml = r.body
    notes = []
    head = xml[:400].decode("utf-8", "replace")
    docs = []
    if 'Version="1.0"' in head:
        docs, note = annotation_models(backend, caller, service_path, client)
        if note:
            notes.append(note)
    try:
        m = modelmod.parse(xml, docs, service_path=base, language=language)
    except modelmod.MetadataError as e:
        raise FetchError(str(e)) from None
    return m, xml, docs, notes


def annotation_models(backend, caller, service_path, client):
    """The V2 annotation models of a service from the gateway catalog, as XML documents.

    The catalog names services by their external name (Title); the path tells which one."""
    name = service_name(service_path)
    if not name or not NAME_RE.match(name):
        return [], "Not a V2 gateway path; annotation models not looked up."
    flt = quote(f"Title eq '{name}'", safe="'")
    r = _get(backend, caller, f"{CATALOG}/ServiceCollection" + _q(client, "", f"$filter={flt}&$format=json"),
             "application/json")
    if r.status != 200:
        return [], f"Catalog not readable ({r.status}): UI annotations only from $metadata."
    try:
        rows = json.loads(r.body).get("d", {}).get("results", [])
    except ValueError:
        return [], "Catalog answered without JSON: UI annotations only from $metadata."
    tail = "/" + (service_path or "").strip("/").lower()
    match = [s for s in rows if str(s.get("ServiceUrl", "")).lower().rstrip("/").endswith(tail.rstrip("/"))]
    if not match:
        match = rows[:1]
    if not match:
        return [], "Service not in the catalog: UI annotations only from $metadata."
    sid = str(match[0].get("ID", ""))
    if not re.match(r"^[A-Za-z0-9_/]{1,80}$", sid):
        return [], "Unexpected catalog id: UI annotations only from $metadata."
    r = _get(backend, caller, f"{CATALOG}/ServiceCollection('{quote(sid, safe='')}')/Annotations"
             + _q(client, "", "$format=json"), "application/json")
    if r.status != 200:
        return [], f"Annotation models not readable ({r.status})."
    try:
        anns = json.loads(r.body).get("d", {}).get("results", [])
    except ValueError:
        return [], "Annotation list without JSON."
    docs = []
    for a in anns[:10]:
        tn, ver = str(a.get("TechnicalName", "")), str(a.get("Version", ""))
        if not tn or not ver:
            continue
        rr = _get(backend, caller, f"{CATALOG}/Annotations(TechnicalName='{quote(tn, safe='')}',"
                  f"Version='{quote(ver, safe='')}')/$value" + _q(client, ""), "application/xml")
        if rr.status == 200:
            docs.append(rr.body)
    note = (f"{len(docs)} annotation model(s) from the gateway catalog merged." if docs
            else "No annotation model in the gateway catalog: UI annotations only from $metadata.")
    return docs, note
