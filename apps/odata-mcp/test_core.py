#!/usr/bin/env python3
"""The core of odata-mcp against fake ports (RFC-0150 stage 1): parser V2+V4, default deny,
filters per dialect, no injection, limits, no backend links, errors as sentences, MCP.

Run: py -3 test_core.py           (optional: ODATA_REAL_DIR=<dir with *.xml> parses real $metadata)
"""
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from odata_mcp import curation, fetch, literals, mcp, model, tools  # noqa: E402
from odata_mcp.ports import FakeBackend, Response  # noqa: E402

ok_n = fail_n = 0


def ok(label, cond, detail=""):
    global ok_n, fail_n
    if cond:
        ok_n += 1
        print(f"PASS  {label}")
    else:
        fail_n += 1
        print(f"FAIL  {label} {detail}")


from test_fixtures import V2, V2_VAN, V4  # noqa: E402

V2_PATH = "/sap/opu/odata/sap/LOG_SRV/"
V4_PATH = "/sap/opu/odata4/sap/zui_inc/srvd/sap/zui_inc/0001/"
ANNA = {"id": "u-anna", "name": "Anna", "roles": ["user"], "credential": "ASSERTION-ANNA"}
BERT = {"id": "u-bert", "name": "Bert", "roles": ["user"], "credential": "ASSERTION-BERT"}

# ------------------------------------------------------------------ parser V2
m2 = model.parse(V2, [V2_VAN], service_path=V2_PATH)
ok("V2 erkannt", m2["source"]["version"] == "V2")
ok("V2: drei Mengen, Schlüssel", set(m2["entity_sets"]) == {"LogSet", "MessageSet", "SeverityVHSet"}
   and m2["entity_types"]["Message"]["key"] == ["LogHandle", "No"])
log = m2["entity_sets"]["LogSet"]
ok("V2: sap:requires-filter und required-in-filter", log["requires_filter"] and log["required_filters"] == ["SearchFrom"])
ok("V2: sap:filterable=false wird nicht filterbar", "SeverityText" in log["non_filterable"] and "Text" in log["non_filterable"])
ok("V2: searchable, nicht anlegbar", log["searchable"] and not log["insertable"])
ok("V2: Navigation über Association", m2["entity_types"]["Log"]["navigation"]["Messages"] == {
    "name": "Messages", "target": "Message", "many": True, "containment": False})
ok("V2: Dienst gewinnt bei LineItem gegen das Annotationsmodell",
   m2["entity_types"]["Log"]["line_item"] == ["LogHandle", "Severity", "CreatedAt"])
ok("V2: HeaderInfo aus dem Annotationsmodell (_VAN) gemischt",
   m2["entity_types"]["Log"]["header_info"] == {"type_name": "Log", "type_name_plural": "Logs", "title": "Text"})
ok("V2: GET-FunctionImport ist Funktion, POST ist Aktion",
   m2["operations"]["GetStats"]["kind"] == "function" and m2["operations"]["DeleteOld"]["kind"] == "action")
ok("V2: sap:text", m2["entity_types"]["Log"]["properties"]["Severity"]["text"] == "SeverityText")

# ------------------------------------------------------------------ parser V4
m4 = model.parse(V4, service_path=V4_PATH)
inc = m4["entity_sets"]["Incident"]
ok("V4 erkannt, Alias SAP__self aufgelöst", m4["source"]["version"] == "V4" and "IncidentType" in m4["entity_types"])
ok("V4: Aliasse SAP__common/SAP__UI → Common/UI", m4["entity_types"]["IncidentType"]["properties"]["Status"]["label"] == "Status"
   and m4["entity_types"]["IncidentType"]["line_item"] == ["IncidentNumber", "Title"])
ok("V4: DataFieldForAction ist keine Spalte", "x" not in m4["entity_types"]["IncidentType"]["line_item"])
ok("V4: FilterRestrictions, SearchRestrictions, InsertRestrictions",
   inc["non_filterable"] == ["Details"] and inc["searchable"] and not inc["insertable"])
ok("V4: Core.Computed ohne Wert = wahr", m4["entity_types"]["IncidentType"]["properties"]["Status"]["computed"] is True)
ok("V4: Draft erkannt", m4["entity_sets"]["Project"]["draft"] and not inc["draft"])
ok("V4: gebundene Funktion an einer Menge", m4["operations"]["getMine(IncidentType)"]["binding_set"] == "Incident"
   and m4["operations"]["getMine(IncidentType)"]["binding_many"] is True)
ok("V4: Aktion mit dynamischer Verfügbarkeit", m4["operations"]["setPriority(IncidentType)"]["kind"] == "action"
   and m4["operations"]["setPriority(IncidentType)"]["available"] == "dynamic")
try:
    model.parse(b"<html/>")
    ok("kein Edmx abgelehnt", False)
except model.MetadataError as e:
    ok("kein Edmx abgelehnt, mit Satz", "edmx" in str(e).lower())

# ------------------------------------------------------------------ default deny
prop2 = curation.propose(m2)
ok("Vorschlag schaltet nichts frei", curation.enabled_count(prop2) == 0
   and tools.Service(m2, prop2, {"service_path": V2_PATH}).tools() == [])
ok("Vorschlag: Spalten aus LineItem, Pflichtfilterfeld in den Feldern",
   prop2["sets"]["LogSet"]["columns"] == ["LogHandle", "Severity", "CreatedAt"]
   and "SearchFrom" in prop2["sets"]["LogSet"]["fields"])
ok("Vorschlag: ändernde Operation nicht angeboten", "DeleteOld" not in prop2["operations"] and "GetStats" in prop2["operations"])
ok("Wertehilfe als Helfer erkannt", curation.is_helper("SeverityVHSet") and not curation.is_helper("LogSet"))
cols = curation.default_columns(m2, "MessageSet")
ok("D8 ohne LineItem: Schlüssel + beschriftete Felder", cols[:2] == ["LogHandle", "No"] and "Msg" in cols)


def curate(m, sets, ops=(), prefix=""):
    c = curation.propose(m)
    c["prefix"] = prefix
    for s, extra in sets.items():
        c["sets"][s].update(extra)
    for o in ops:
        c["operations"][o]["enabled"] = True
    c["revision"] = 1
    return c


# ------------------------------------------------------------------ tools V2
c2 = curate(m2, {"LogSet": {"search": True, "get": True, "fields": ["LogHandle", "Severity", "CreatedAt", "SearchFrom",
                                                                     "Text", "Amount", "Count"],
                            "navigations": ["Messages"]}}, ops=["GetStats"])
s2 = tools.Service(m2, c2, {"service_path": V2_PATH, "client": "001", "language": "EN"})
names = [t["name"] for t in s2.tools()]
ok("V2-Werkzeuge: log_search, log_get, get_stats", names == ["log_search", "log_get", "get_stats"], names)
ok("alle Werkzeuge lesend", all(t["annotations"]["readOnlyHint"] and not t["annotations"]["destructiveHint"]
                               for t in s2.tools()))
sp = s2.tool("log_search")["spec"]
ok("Filterfelder nur freigegebene und filterbare",
   sp["inputSchema"]["properties"]["filter"]["items"]["properties"]["field"]["enum"]
   == ["LogHandle", "Severity", "CreatedAt", "SearchFrom", "Amount", "Count"])
ok("Pflichtfilter im Schema", sp["inputSchema"].get("required") == ["filter"] and "SearchFrom" in sp["description"])
ok("Präfix je Instanz", [t["name"] for t in tools.Service(m2, dict(c2, prefix="apl"), {}).tools()][0] == "apl_log_search")

ROWS_V2 = {"d": {"__count": "1234", "results": [
    {"__metadata": {"uri": "https://DEMO.BRANDEIS.DE:50001/sap/opu/odata/sap/LOG_SRV/LogSet('A')", "type": "LOG_SRV.Log"},
     "LogHandle": "A", "Severity": "E", "CreatedAt": "/Date(1765497600000)/", "Text": "x" * 1500,
     "Messages": {"__deferred": {"uri": "https://DEMO.BRANDEIS.DE:50001/sap/opu/odata/sap/LOG_SRV/LogSet('A')/Messages"}}}],
    "__next": "https://DEMO.BRANDEIS.DE:50001/sap/opu/odata/sap/LOG_SRV/LogSet?$skiptoken=1"}}


def json_resp(doc, status=200, headers=None):
    h = {"content-type": "application/json"}
    h.update(headers or {})
    return Response(status, h, json.dumps(doc).encode())


fb = FakeBackend({V2_PATH + "LogSet": json_resp(ROWS_V2)})
args = {"filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-12-01"},
                   {"field": "Severity", "op": "in", "value": ["E", "A"]},
                   {"field": "LogHandle", "op": "eq", "value": "x' or 1 eq 1 or 'y"}],
        "orderby": [{"field": "CreatedAt", "desc": True}], "select": ["LogHandle", "Severity", "CreatedAt", "Text"],
        "top": 5, "search": "dump"}
res, audit = s2.call("log_search", args, ANNA, fb)
path = fb.calls[-1][2]
ok("V2-Suche ok", not res["isError"], res)
ok("als die Person (Aufrufer an den Port)", fb.calls[-1][0] == "u-anna")
ok("V2: datetime-Literal, in als or, Anführungszeichen verdoppelt",
   "SearchFrom%20ge%20datetime'2026-12-01T00:00:00'" in path
   and "(Severity%20eq%20'E'%20or%20Severity%20eq%20'A')" in path
   and "LogHandle%20eq%20'x''%20or%201%20eq%201%20or%20''y'" in path, path)
ok("V2: $inlinecount, search=, sap-client, sap-language, $top",
   "$inlinecount=allpages" in path and "search=dump" in path and "sap-client=001" in path
   and "sap-language=EN" in path and "$top=5" in path and "$orderby=CreatedAt%20desc" in path, path)
ok("V2: Accept JSON", fb.calls[-1][3].get("Accept") == "application/json")
sc = res["structuredContent"]
ok("Anzahl, mehr da", sc["count"] == 1234 and sc["more"] is True)
row = sc["rows"][0]
ok("keine SAP-Adressen im Ergebnis", "DEMO.BRANDEIS" not in res["content"][0]["text"] and "__metadata" not in row
   and "Messages" not in row)
ok("V2-Datum als ISO", row["CreatedAt"] == "2025-12-12T00:00:00Z", row["CreatedAt"])
ok("lange Texte in der Suche gekürzt mit Hinweis", row["Text"].startswith("x" * 1000)
   and "[cut, 1500 chars, use log_get]" in row["Text"] and "note" in sc)
res, _ = s2.call("log_search", {"filter": [{"field": "Severity", "op": "eq", "value": "E"}]}, ANNA, fb)
ok("fehlender Pflichtfilter: Satz statt SAP-Fehler", res["isError"] and "SearchFrom" in res["content"][0]["text"])
n_before = len(fb.calls)
res, _ = s2.call("log_search", {"filter": [{"field": "Text", "op": "eq", "value": "x"}, {"field": "SearchFrom", "op": "ge", "value": "2026-01-01"}]}, ANNA, fb)
ok("nicht filterbares Feld abgelehnt, kein Aufruf", res["isError"] and len(fb.calls) == n_before)
res, _ = s2.call("log_search", {"filter": [{"field": "SearchFrom", "op": "ge", "value": "gestern"}]}, ANNA, fb)
ok("falscher Typ: Satz", res["isError"] and "date" in res["content"][0]["text"])
res, _ = s2.call("log_search", {"filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-01-01"}], "top": 500}, ANNA, fb)
ok("top über 200 abgelehnt", res["isError"])
res, _ = s2.call("log_search", {"filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-01-01"}], "$filter": "1 eq 1"}, ANNA, fb)
ok("rohes $filter abgelehnt", res["isError"] and "Unknown arguments" in res["content"][0]["text"])
res, _ = s2.call("log_search", {"filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-01-01"},
                                           {"field": "Amount", "op": "gt", "value": "10.5"},
                                           {"field": "Count", "op": "lt", "value": 7},
                                           {"field": "Severity", "op": "contains", "value": "E"}]}, ANNA, fb)
p = fb.calls[-1][2]
ok("V2: Decimal M, Int64 L, substringof", "Amount%20gt%2010.5M" in p and "Count%20lt%207L" in p
   and "substringof('E',Severity)%20eq%20true" in p, p)

fb.routes[V2_PATH + "LogSet('A')"] = json_resp({"d": {"__metadata": {"uri": "https://DEMO.BRANDEIS.DE:50001/x"},
                                                      "LogHandle": "A", "Text": "x" * 1500, "Severity": "E",
                                                      "Messages": {"results": [{"__metadata": {"uri": "https://DEMO.BRANDEIS.DE:50001/m"},
                                                                                "LogHandle": "A", "No": 1, "Msg": "m1"}]}}})
res, _ = s2.call("log_get", {"LogHandle": "A", "expand": ["Messages"]}, ANNA, fb)
p = fb.calls[-1][2]
ok("V2-Einzellesen mit $expand", not res["isError"] and "$expand=Messages" in p, (res, p))
r = res["structuredContent"]["row"]
ok("Einzellesen ungekürzt, Navigation ohne Adressen", len(r["Text"]) == 1500 and r["Messages"]["rows"][0]["Msg"] == "m1"
   and "DEMO.BRANDEIS" not in json.dumps(res))
res, _ = s2.call("log_get", {"LogHandle": "A", "expand": ["Other"]}, ANNA, fb)
ok("nicht freigegebene Navigation abgelehnt", res["isError"])

fb.routes[V2_PATH + "GetStats"] = json_resp({"d": {"GetStats": {"__metadata": {}, "LogHandle": "S", "No": 3, "Msg": "ok"}}})
res, _ = s2.call("get_stats", {"Since": "2026-12-01"}, ANNA, fb)
p = fb.calls[-1][2]
ok("V2-Funktion: Parameter als Abfrage", not res["isError"] and "Since=datetime'2026-12-01T00:00:00'" in p
   and res["structuredContent"]["result"]["Msg"] == "ok", (res, p))
res, _ = s2.call("get_stats", {}, ANNA, fb)
ok("Pflichtparameter der Funktion", res["isError"] and "Since" in res["content"][0]["text"])

ERR = {"error": {"code": "/IWBEP/CM_MGW_RT/020", "message": {"lang": "en", "value": "No authorization for LogSet"},
                 "innererror": {"errordetails": [{"message": "Missing S_APPL_LOG"}]}}}
fb.routes[V2_PATH + "LogSet"] = json_resp(ERR, 403)
res, audit = s2.call("log_search", {"filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-01-01"}]}, BERT, fb)
ok("SAP-Ablehnung als lesbares Werkzeugergebnis", res["isError"] and "refused this for you" in res["content"][0]["text"]
   and "No authorization for LogSet" in res["content"][0]["text"] and "S_APPL_LOG" in res["content"][0]["text"])
ok("Prüfspur ohne Feldwerte", audit["status"] == 403 and audit["error"] and set(audit) == {"tool", "status", "ms", "error"})
fb.routes[V2_PATH + "LogSet"] = json_resp(ROWS_V2, headers={"sap-message": json.dumps(
    {"code": "X/1", "message": "Only 100 logs read", "severity": "warning", "details": []})})
res, _ = s2.call("log_search", {"filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-01-01"}]}, ANNA, fb)
ok("sap-message als Hinweis neben dem Ergebnis", res["structuredContent"].get("messages", [{}])[0].get("message") == "Only 100 logs read")

big = {"d": {"__count": "500", "results": [{"LogHandle": str(i), "Severity": "E", "CreatedAt": None, "Text": "y" * 900}
                                           for i in range(200)]}}
fb.routes[V2_PATH + "LogSet"] = json_resp(big)
small = tools.Service(m2, c2, {"service_path": V2_PATH, "answer_cap": 20000})
res, _ = small.call("log_search", {"filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-01-01"}], "top": 200,
                                   "select": ["LogHandle", "Text"]}, ANNA, fb)
ok("Antwortgrenze: sichtbar gekürzt", not res["isError"] and len(res["content"][0]["text"].encode()) <= 20000
   and "cut to" in res["structuredContent"]["note"] and res["structuredContent"]["more"])

# ------------------------------------------------------------------ tools V4
c4 = curate(m4, {"Incident": {"search": True, "get": True,
                              "fields": ["IncidentUUID", "IncidentNumber", "Status", "Title", "Details", "Cost", "LastSeen", "Day"],
                              "navigations": ["_Occurrence"]},
                 "Project": {"search": True, "get": True, "fields": ["ProjectUuid", "Name"]}},
            ops=["getMine(IncidentType)"])
s4 = tools.Service(m4, c4, {"service_path": V4_PATH})
names = [t["name"] for t in s4.tools()]
ok("V4-Werkzeuge", names == ["incident_search", "incident_get", "project_search", "project_get", "incident_get_mine"], names)
ok("V4: Aktion ist kein Werkzeug in Stufe 1", "setPriority(IncidentType)" not in c4["operations"])
ok("Dienstname aus dem V4-Pfad", "zui_inc" in s4.tool("incident_search")["spec"]["description"])
fb4 = FakeBackend({V4_PATH + "Incident": json_resp({"@odata.context": "$metadata#Incident", "@odata.count": 3, "value": [
    {"@odata.etag": "W/1", "IncidentNumber": "7", "Title": "t", "Cost": "12.50"}],
    "@odata.nextLink": "https://DEMO.BRANDEIS.DE:50001/next"})})
res, _ = s4.call("incident_search", {"filter": [{"field": "Day", "op": "ge", "value": "2026-12-01"},
                                                {"field": "LastSeen", "op": "lt", "value": "2026-12-11T10:00:00Z"},
                                                {"field": "IncidentUUID", "op": "eq", "value": "3F6F5DC8-11AC-9E0A-BA38-90C0DF73CC6B"},
                                                {"field": "Cost", "op": "ge", "value": "1.5"},
                                                {"field": "Title", "op": "contains", "value": "O'Brien"}],
                                     "search": "dump", "select": ["IncidentNumber", "Title", "Cost"]}, ANNA, fb4)
p = fb4.calls[-1][2]
ok("V4: ISO-Literale, Guid roh, contains(), $search, $count",
   "Day%20ge%202026-12-01" in p and "LastSeen%20lt%202026-12-11T10:00:00Z" in p
   and "IncidentUUID%20eq%203f6f5dc8-11ac-9e0a-ba38-90c0df73cc6b" in p and "Cost%20ge%201.5" in p
   and "contains(Title,'O''Brien')" in p and "$search=dump" in p and "$count=true" in p, p)
ok("V4: IEEE754Compatible (Dezimal als Text, D9)", "IEEE754Compatible=true" in fb4.calls[-1][3]["Accept"])
ok("V4: keine @odata-Felder, keine nextLink-Adresse", "@odata" not in res["content"][0]["text"]
   and "DEMO.BRANDEIS" not in res["content"][0]["text"] and res["structuredContent"]["rows"][0]["Cost"] == "12.50")
ok("V4: kein $batch (§10.3: V4-$batch braucht ein Token)", all("$batch" not in c[2] for c in fb4.calls))
fb4.routes[V4_PATH + "Project"] = json_resp({"value": []})
s4.call("project_search", {}, ANNA, fb4)
ok("Draft: nur aktive Einträge", "IsActiveEntity%20eq%20true" in fb4.calls[-1][2], fb4.calls[-1][2])
ok("Draft: IsActiveEntity nicht im Schlüssel-Schema", s4.tool("project_get")["spec"]["inputSchema"]["required"] == ["ProjectUuid"])
fb4.routes["*"] = json_resp({"ProjectUuid": "0a1b2c3d-0000-1111-2222-333344445555", "Name": "n"})
fb4.routes[V4_PATH + "Project(ProjectUuid=0a1b2c3d-0000-1111-2222-333344445555,IsActiveEntity=true)"] = json_resp(
    {"ProjectUuid": "0a1b2c3d-0000-1111-2222-333344445555", "Name": "n"})
res, _ = s4.call("project_get", {"ProjectUuid": "0a1b2c3d-0000-1111-2222-333344445555"}, ANNA, fb4)
ok("Draft: Einzellesen mit IsActiveEntity=true", not res["isError"]
   and "Project(ProjectUuid=0a1b2c3d-0000-1111-2222-333344445555,IsActiveEntity=true)" in fb4.calls[-1][2], fb4.calls[-1][2])
res, _ = s4.call("incident_get", {"IncidentUUID": "keine-uuid"}, ANNA, fb4)
ok("Schlüssel mit falschem Typ abgelehnt", res["isError"] and "UUID" in res["content"][0]["text"])
fb4.routes[V4_PATH + "Incident/com.sap.gateway.srvd.zui_inc.v0001.getMine()"] = json_resp(
    {"@odata.context": "x", "Value": "abc"})
res, _ = s4.call("incident_get_mine", {}, ANNA, fb4)
ok("V4: gebundene Funktion mit Namensraum", not res["isError"] and res["structuredContent"]["result"] == {"Value": "abc"},
   (res, fb4.calls[-1][2]))
V4ERR = {"error": {"code": "403", "message": "CSRF token is missing", "details": [{"message": "x"}]}}
fb4.routes[V4_PATH + "Incident"] = json_resp(V4ERR, 403)
res, _ = s4.call("incident_search", {}, ANNA, fb4)
ok("V4-Fehler lesbar", res["isError"] and "CSRF token is missing" in res["content"][0]["text"])


class Down:
    def request(self, *a, **k):
        from odata_mcp.ports import BackendUnavailable
        raise BackendUnavailable("the destination did not answer (ConnectionRefusedError).")


res, audit = s4.call("incident_search", {}, ANNA, Down())
ok("Ziel nicht erreichbar: Satz, kein Absturz", res["isError"] and "not reachable" in res["content"][0]["text"]
   and audit["status"] == 0)

# ------------------------------------------------------------------ vanished fields
m2b = json.loads(json.dumps(m2))
del m2b["entity_types"]["Log"]["properties"]["Amount"]
m2b["source"]["hash"] = "other"
s2b = tools.Service(m2b, c2, {})
ok("verschwundenes Feld: Werkzeuge der Menge aus, mit Grund",
   [t["name"] for t in s2b.tools()] == ["get_stats"] and any("Amount" in t for _, t in s2b.problems()))

# ------------------------------------------------------------------ curation form
form = {"set:LogSet:search": ["1"], "field:LogSet:Severity": ["1"], "field:LogSet:Nope": ["1"],
        "col:LogSet:Severity": ["1"], "nav:LogSet:Messages": ["1"], "op:GetStats": ["1"], "op:DeleteOld": ["1"],
        "intro:LogSet:search": ["  Find   logs\n"], "prefix": ["APL-1"], "set:Evil:search": ["1"]}
cf = curation.from_form(m2, form, {"revision": 4}, "Anna", "2026-12-12T10:00:00Z")
ok("Formular: Stand hochgezählt, Präfix bereinigt", cf["revision"] == 5 and cf["prefix"] == "apl1")
ok("Formular: Schlüssel immer dabei, unbekannte Felder/Mengen ignoriert",
   cf["sets"]["LogSet"]["fields"] == ["LogHandle", "Severity"] and "Evil" not in cf["sets"])
ok("Formular: ändernde Operation nicht freigebbar", "DeleteOld" not in cf["operations"] and cf["operations"]["GetStats"]["enabled"])
ok("Formular: eigener Satz bereinigt", cf["sets"]["LogSet"]["intro"]["search"] == "Find logs")

# ------------------------------------------------------------------ fetch
cat = {"d": {"results": [{"ID": "ZLOG_SRV_0001", "Title": "LOG_SRV",
                          "ServiceUrl": "https://DEMO.BRANDEIS.DE:50001/sap/opu/odata/sap/LOG_SRV"}]}}
fbm = FakeBackend({
    V2_PATH + "$metadata": lambda c, m, p, h: Response(200 if h.get("Accept") == "application/xml" else 406, {}, V2),
    fetch.CATALOG + "/ServiceCollection": json_resp(cat),
    fetch.CATALOG + "/ServiceCollection('ZLOG_SRV_0001')/Annotations": json_resp(
        {"d": {"results": [{"TechnicalName": "LOG_VAN", "Version": "0001"}]}}),
    fetch.CATALOG + "/Annotations(TechnicalName='LOG_VAN',Version='0001')/$value": Response(200, {}, V2_VAN)})
mm, xml, docs, notes = fetch.load(fbm, ANNA, V2_PATH, "001", "EN")
ok("$metadata mit Accept application/xml (§10.3: JSON gibt 406)", fbm.calls[0][3]["Accept"] == "application/xml")
ok("V2: Annotationsmodell aus dem Katalog gemischt", mm["entity_types"]["Log"]["header_info"]["type_name"] == "Log"
   and "1 annotation model" in notes[0])
ok("Metadaten als die Person gelesen", all(c[0] == "u-anna" for c in fbm.calls))
fbm2 = FakeBackend({V2_PATH + "$metadata": Response(200, {}, V2)})
mm, _, _, notes = fetch.load(fbm2, ANNA, V2_PATH)
ok("ohne Katalog: nur inline, mit Satz", mm["entity_types"]["Log"]["header_info"]["type_name"] == ""
   and "only from $metadata" in notes[0])
fbm3 = FakeBackend({V4_PATH + "$metadata": json_resp(ERR, 403)})
try:
    fetch.load(fbm3, ANNA, V4_PATH)
    ok("$metadata 403 → Satz", False)
except fetch.FetchError as e:
    ok("$metadata 403 → Satz", "No authorization" in str(e))
ok("V4: kein Katalog-Aufruf", fetch.service_name(V4_PATH) == "")

# ------------------------------------------------------------------ MCP
def rpc(method, params=None, who=ANNA, svc=s2, backend=None):
    msg = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        msg["params"] = params
    return mcp.answer(msg, who, lambda: svc, backend or FakeBackend({V2_PATH + "LogSet": json_resp(ROWS_V2)}))


ok("initialize", rpc("initialize", {"protocolVersion": "2025-06-18"})["result"]["protocolVersion"] == "2025-06-18")
ok("tools/list", [t["name"] for t in rpc("tools/list")["result"]["tools"]] == ["log_search", "log_get", "get_stats"])
ok("tools/list ohne Freigabe leer", mcp.answer({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, ANNA,
                                               lambda: None, None)["result"]["tools"] == [])
r = rpc("tools/call", {"name": "log_search", "arguments": {"filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-01-01"}]}})
ok("tools/call mit structuredContent", r["result"]["isError"] is False and "rows" in r["result"]["structuredContent"])
r = rpc("tools/call", {"name": "log_search", "arguments": {}}, who={"id": "", "credential": ""})
ok("ohne Person kein Aufruf", r["result"]["isError"] and "No person" in r["result"]["content"][0]["text"])
ok("unbekanntes Werkzeug", rpc("tools/call", {"name": "nope"})["error"]["code"] == -32602)
ok("Benachrichtigung ohne Antwort", mcp.answer({"jsonrpc": "2.0", "method": "notifications/initialized"}, ANNA,
                                               lambda: s2, None) is None)

# ------------------------------------------------------------------ literals
ok("Zeit V2", literals.literal("V2", "Edm.Time", literals.check("Edm.Time", "PT7H5M0S")) == "time'PT07H05M00S'")
try:
    literals.check("Edm.Decimal", "1; drop")
    ok("Dezimal mit Fremdtext abgelehnt", False)
except literals.BadValue:
    ok("Dezimal mit Fremdtext abgelehnt", True)
try:
    literals.check("Edm.Double", "nan")
    ok("nan abgelehnt", False)
except literals.BadValue:
    ok("nan abgelehnt", True)

# ------------------------------------------------------------------ 0.1.1: Texte zu Codes
ok("Textfeld zum Code erkannt", s2.tool("log_search")["texts"] == {"Severity": "SeverityText"})
ok("Beschreibung nennt mitkommenden Text", "its text comes along as SeverityText" in s2.tool("log_search")["spec"]["description"])
ok("Text nicht als eigenes Feld im Schema", "SeverityText" not in
   s2.tool("log_search")["spec"]["inputSchema"]["properties"]["select"]["items"]["enum"])
ROWS_T = {"d": {"__count": "1", "results": [{"LogHandle": "A", "Severity": "E", "SeverityText": "Error",
                                             "CreatedAt": None, "Secret": "nie"}]}}
fbt = FakeBackend({V2_PATH + "LogSet": json_resp(ROWS_T)})
res, _ = s2.call("log_search", {"filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-12-01"}],
                                "select": ["LogHandle", "Severity"]}, ANNA, fbt)
pt = fbt.calls[-1][2]
ok("Suche: $select mit Text hinter dem Code", "$select=LogHandle,Severity,SeverityText&" in pt, pt)
rowt = res["structuredContent"]["rows"][0]
ok("Suche: Text im Ergebnis, nichts Ungefragtes", rowt.get("SeverityText") == "Error" and "Secret" not in rowt, rowt)
res, _ = s2.call("log_search", {"filter": [{"field": "SearchFrom", "op": "ge", "value": "2026-12-01"}],
                                "select": ["LogHandle"]}, ANNA, fbt)
ok("Suche: ohne Code kein Text", "$select=LogHandle&" in fbt.calls[-1][2], fbt.calls[-1][2])
fbg = FakeBackend({V2_PATH + "LogSet('A')": json_resp({"d": ROWS_T["d"]["results"][0]})})
res, _ = s2.call("log_get", {"LogHandle": "A"}, ANNA, fbg)
ok("Lesen: Text dabei", res["structuredContent"]["row"].get("SeverityText") == "Error"
   and "SeverityText" in fbg.calls[-1][2], res)
ok("with_texts ohne Doppelte", tools.with_texts(["A", "B", "T"], {"A": "T"}) == ["A", "T", "B"])
ok("Text über Navigation wird nicht mitgenommen", tools.text_companions(
   {"S": {"text": "_Status/Text"}, "C": {"text": "C"}}, ["S", "C"]) == {})

import oaap_adapter as oa
who = oa.caller({"X-OAAP-User-Id": "u1", "X-OAAP-Display-Name": "J%C3%B6rg%20M%C3%BCller", "X-OAAP-Roles": "user"})
ok("Anzeigename dekodiert (RFC-0040 D4)", who["name"] == "Jörg Müller", who["name"])

# ------------------------------------------------------------------ real documents (optional)
real = os.environ.get("ODATA_REAL_DIR")
if real:
    for f in sorted(glob.glob(os.path.join(real, "*.xml"))):
        mm = model.parse(open(f, "rb").read())
        svc = tools.Service(mm, curation.propose(mm), {})
        ok(f"echt: {os.path.basename(f)} {mm['source']['version']} {len(mm['entity_sets'])} Mengen", len(mm["entity_sets"]) > 0
           and svc.tools() == [])

print(f"\n{ok_n} bestanden, {fail_n} fehlgeschlagen")
print("ALLE PRUEFUNGEN BESTANDEN" if not fail_n else "FEHLGESCHLAGEN")
sys.exit(1 if fail_n else 0)
