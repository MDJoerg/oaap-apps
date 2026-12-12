"""Approved parts of a service → MCP tools, and the call of one tool (RFC-0150 §2.3, §2.4, §6).

    svc = Service(model, curation, config)
    svc.tools()            -> [tool spec for tools/list]
    svc.problems()         -> [(tool or set, sentence)]   approved but switched off
    svc.call(name, args, caller, backend) -> (result, audit)

Stage 1 is read only: `<set>_search`, `<set>_get` and reading functions. Every tool
is `readOnlyHint: true`. Writes come with stage 2 (D6).

Config (dict): service_path, client ("001" or ""), language ("EN"), top_default 20,
top_max 200, cut 1000, answer_cap 262144.
"""
import json
import re
import time
from urllib.parse import quote

from . import literals
from .curation import is_readable_operation

OPS = ("eq", "ne", "gt", "ge", "lt", "le", "in", "contains", "startswith")
STRING_OPS = ("contains", "startswith")
IN_MAX = 50
NAV_ROWS_MAX = 50
SAFE = "'(),=:@$*/!~-._"
DRAFT_FIELDS = ("IsActiveEntity",)
V2_DATE_RE = re.compile(r"^/Date\((-?\d+)(?:[+-]\d{4})?\)/$")


def snake(name):
    s = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", name or "")
    s = re.sub(r"(?<=[A-Z])([A-Z][a-z])", r"_\1", s)
    s = re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").lower()
    return s or "x"


def set_stem(set_name):
    s = snake(set_name)
    for suffix in ("_set", "_collection"):
        if s.endswith(suffix) and len(s) > len(suffix):
            return s[: -len(suffix)]
    return s


def tool_name(prefix, stem, op):
    name = "_".join(x for x in (prefix, stem, op) if x)
    if len(name) > 64:
        keep = 64 - len(op) - 1 - (len(prefix) + 1 if prefix else 0)
        name = "_".join(x for x in (prefix, stem[:keep].rstrip("_"), op) if x)
    return name


def service_label(path):
    """'/sap/opu/odata4/sap/g/srvd/sap/zui_x/0001/' → 'zui_x'; V2 → the last segment."""
    seg = [x for x in (path or "").split("/") if x]
    if "srvd" in seg:
        i = len(seg) - 1 - seg[::-1].index("srvd")
        if len(seg) > i + 2:
            return seg[i + 2]
    return (seg[-1] if seg else "").split(";", 1)[0]


def text_companions(props, fields):
    """{code field: its text field} for approved fields whose Common.Text / sap:text names a
    plain property of the same type. A code without its text means nothing to a model; the
    text is the same row's data, so approving the code approves its text (0.1.1)."""
    out = {}
    for f in fields:
        t = (props.get(f) or {}).get("text") or ""
        if t and t != f and t in props and "/" not in t:
            out[f] = t
    return out


def with_texts(fields, texts):
    """The fields in order, each code followed by its text field, no duplicates."""
    out = []
    for f in fields:
        out.append(f)
        if f in texts:
            out.append(texts[f])
    return list(dict.fromkeys(out))


class Refused(Exception):
    """A tool refuses: the sentence goes back as a tool result with isError."""


class Service:
    def __init__(self, model, curation, config=None):
        self.m = model
        self.c = curation or {}
        cfg = dict(config or {})
        self.ver = model["source"]["version"]
        self.path = (cfg.get("service_path") or model["source"].get("service_path") or "").rstrip("/") + "/"
        self.client = str(cfg.get("client") or "").strip()
        self.lang = str(cfg.get("language") or "").strip()
        self.top_default = int(cfg.get("top_default") or 20)
        self.top_max = int(cfg.get("top_max") or 200)
        self.cut = int(cfg.get("cut") or 1000)
        self.cap = int(cfg.get("answer_cap") or 262144)
        self.service_label = cfg.get("label") or service_label(self.path)
        self._tools, self._problems = self._build()

    # ------------------------------------------------------------- build
    def tools(self):
        return [t["spec"] for t in self._tools.values()]

    def problems(self):
        return list(self._problems)

    def tool(self, name):
        return self._tools.get(name)

    def _build(self):
        tools, problems = {}, []
        prefix = self.c.get("prefix") or ""
        for set_name, sc in sorted((self.c.get("sets") or {}).items()):
            if not (sc.get("search") or sc.get("get")):
                continue
            es = self.m["entity_sets"].get(set_name)
            if not es:
                problems.append((set_name, "The entity set is no longer in the service; approve again."))
                continue
            et = self.m["entity_types"].get(es["type"]) or {}
            props = et.get("properties", {})
            missing = [f for f in sc.get("fields", []) if f not in props]
            if missing:
                problems.append((set_name, "Approved fields vanished from the service: "
                                 + ", ".join(missing[:8]) + ". Approve again."))
                continue
            fields = [f for f in sc.get("fields", []) if f in props]
            texts = text_companions(props, fields)
            req = [f for f in es.get("required_filters", []) if f not in fields]
            if req and sc.get("search"):
                problems.append((set_name, "Search needs the required filter fields "
                                 + ", ".join(req) + " approved."))
            stem = set_stem(set_name)
            get_name = tool_name(prefix, stem, "get")
            if sc.get("search") and not (req):
                spec = self._search_spec(set_name, es, et, fields, sc, tool_name(prefix, stem, "search"),
                                         get_name if sc.get("get") else "")
                tools[spec["name"]] = {"kind": "search", "set": set_name, "fields": fields, "spec": spec,
                                       "texts": texts,
                                       "columns": [f for f in sc.get("columns", []) if f in fields] or fields[:8]}
            if sc.get("get"):
                navs = [n for n in sc.get("navigations", []) if n in et.get("navigation", {})]
                spec = self._get_spec(set_name, es, et, fields, navs, sc, get_name)
                tools[spec["name"]] = {"kind": "get", "set": set_name, "fields": fields, "spec": spec,
                                       "texts": texts,
                                       "navigations": navs}
        for op_name, oc in sorted((self.c.get("operations") or {}).items()):
            if not oc.get("enabled"):
                continue
            op = self.m["operations"].get(op_name)
            if not op:
                problems.append((op_name, "The operation is no longer in the service; approve again."))
                continue
            if not is_readable_operation(op):
                problems.append((op_name, "Only reading functions are tools in this stage."))
                continue
            if op.get("bound") and not op.get("binding_set"):
                problems.append((op_name, "Bound to a type without an entity set; not callable."))
                continue
            stem = (set_stem(op["binding_set"]) + "_" if op.get("bound") else "") + snake(op.get("op_name") or op_name)
            name = tool_name(prefix, "", stem)
            spec = self._function_spec(op, oc, name)
            tools[spec["name"]] = {"kind": "function", "op": op_name, "spec": spec}
        return tools, problems

    def _label(self, set_name, es, et):
        hi = et.get("header_info") or {}
        return hi.get("type_name_plural") or es.get("label") or et.get("label") or set_name

    def _field_line(self, et, es, f):
        p = et["properties"][f]
        bits = [p.get("type", "").replace("Edm.", "").lower()]
        if p.get("label") and p["label"] != f:
            bits.insert(0, p["label"])
        if f in es.get("non_filterable", []) or not es.get("filterable", True):
            bits.append("not filterable")
        if p.get("text"):
            t = p["text"]
            bits.append(f"its text comes along as {t}" if t in et["properties"] and t != f
                        else f"text in {t}")
        return f"{f} ({'; '.join(b for b in bits if b)})"

    def _search_spec(self, set_name, es, et, fields, sc, name, get_name):
        label = self._label(set_name, es, et)
        filterable = self.filterable(es, fields)
        sortable = [f for f in fields if f not in es.get("non_sortable", []) and es.get("sortable", True)]
        intro = (sc.get("intro") or {}).get("search") or (
            f"Search {label} in the SAP service {self.service_label} (entity set {set_name}).")
        lines = [intro,
                 f"Returns at most `top` rows (default {self.top_default}, max {self.top_max}) "
                 f"and the total count. Texts longer than {self.cut} characters are cut"
                 + (f"; use {get_name} for one row in full." if get_name else "."),
                 "Fields: " + "; ".join(self._field_line(et, es, f) for f in fields) + "."]
        if es.get("requires_filter") or es.get("required_filters"):
            req = es.get("required_filters") or []
            lines.append("This search needs a filter" + (f" on {', '.join(req)}." if req else "."))
        if es.get("draft"):
            lines.append("Only active (saved) entries are searched.")
        props = {
            "filter": {"type": "array", "description": "Conditions, all must hold (AND). "
                       "`in` takes a list of values (OR).", "maxItems": 20,
                       "items": {"type": "object", "required": ["field", "op", "value"],
                                 "properties": {"field": {"type": "string", "enum": filterable},
                                                "op": {"type": "string", "enum": list(OPS)},
                                                "value": {"description": "A value of the field's type; "
                                                          "a list for `in`. Dates as 2026-12-01."}}}},
            "orderby": {"type": "array", "maxItems": 5,
                        "items": {"type": "object", "required": ["field"],
                                  "properties": {"field": {"type": "string", "enum": sortable},
                                                 "desc": {"type": "boolean"}}}},
            "select": {"type": "array", "items": {"type": "string", "enum": fields},
                       "description": "Fields to return; default: " + ", ".join(
                           [f for f in sc.get("columns", []) if f in fields] or fields[:8]) + "."},
            "top": {"type": "integer", "minimum": 1, "maximum": self.top_max, "default": self.top_default},
            "skip": {"type": "integer", "minimum": 0, "default": 0},
        }
        if not filterable:
            props.pop("filter")
        if not sortable:
            props.pop("orderby")
        if es.get("searchable"):
            props["search"] = {"type": "string", "maxLength": 200, "description": "Free text search."}
        schema = {"type": "object", "properties": props, "additionalProperties": False}
        if (es.get("requires_filter") or es.get("required_filters")) and filterable:
            schema["required"] = ["filter"]
        return self._spec(name, f"Search {label}", "\n".join(lines), schema)

    def filterable(self, es, fields):
        if not es.get("filterable", True):
            return []
        return [f for f in fields if f not in es.get("non_filterable", [])]

    def _key_props(self, et, draft):
        out, req = {}, []
        for k in et.get("key", []):
            if draft and k in DRAFT_FIELDS:
                continue
            p = et["properties"].get(k, {"type": "Edm.String"})
            out[k] = literals.json_schema(p)
            req.append(k)
        return out, req

    def _get_spec(self, set_name, es, et, fields, navs, sc, name):
        label = (et.get("header_info") or {}).get("type_name") or self._label(set_name, es, et)
        key_props, req = self._key_props(et, es.get("draft"))
        intro = (sc.get("intro") or {}).get("get") or (
            f"Read one {label} by its key from the SAP service {self.service_label} (entity set {set_name}).")
        lines = [intro, "Returns all approved fields in full: " + ", ".join(fields) + "."]
        props = dict(key_props)
        if navs:
            lines.append("`expand` adds related entries (at most "
                         f"{NAV_ROWS_MAX} each): " + ", ".join(navs) + ".")
            props["expand"] = {"type": "array", "items": {"type": "string", "enum": navs}}
        schema = {"type": "object", "properties": props, "required": req, "additionalProperties": False}
        return self._spec(name, f"Read {label}", "\n".join(lines), schema)

    def _function_spec(self, op, oc, name):
        props, req = {}, []
        if op.get("bound") and not op.get("binding_many"):
            es = self.m["entity_sets"][op["binding_set"]]
            et = self.m["entity_types"].get(es["type"]) or {}
            kp, kr = self._key_props(et, es.get("draft"))
            props.update(kp)
            req += kr
        for p in op.get("params", []):
            props[p["name"]] = literals.json_schema(p)
            if p.get("nullable") is False:
                req.append(p["name"])
        label = op.get("label") or op.get("op_name") or op["name"]
        intro = oc.get("intro") or (f"Call the reading function {op.get('op_name') or op['name']} "
                                    f"({label}) of the SAP service {self.service_label}.")
        rt = op.get("returns") or {}
        lines = [intro, "Returns " + ("a list of " if rt.get("many") else "") + (rt.get("type") or "a result") + "."]
        schema = {"type": "object", "properties": props, "additionalProperties": False}
        if req:
            schema["required"] = req
        return self._spec(name, label, "\n".join(lines), schema)

    def _spec(self, name, title, description, schema):
        return {"name": name, "title": title, "description": description, "inputSchema": schema,
                "annotations": {"title": title, "readOnlyHint": True, "destructiveHint": False,
                                "idempotentHint": True, "openWorldHint": False}}

    # ------------------------------------------------------------- call
    def call(self, name, args, caller, backend):
        """→ (MCP tool result, audit dict). Never raises for a refusal or an SAP error."""
        t0 = time.monotonic()
        audit = {"tool": name, "status": None, "ms": 0}
        t = self._tools.get(name)
        try:
            if not t:
                raise Refused(f"Unknown tool {name}.")
            if not isinstance(args, dict):
                raise Refused("Arguments must be an object.")
            if t["kind"] == "search":
                result = self._search(t, args, caller, backend, audit)
            elif t["kind"] == "get":
                result = self._get(t, args, caller, backend, audit)
            else:
                result = self._function(t, args, caller, backend, audit)
        except (Refused, literals.BadValue) as e:
            result = _error(str(e))
        except BackendError as e:
            result = _error(str(e))
        except Exception as e:  # noqa: BLE001 -- a sentence, never a crash of the door
            result = _error(f"The call failed inside the app ({type(e).__name__}).")
        audit["ms"] = int((time.monotonic() - t0) * 1000)
        audit["error"] = bool(result.get("isError"))
        return result, audit

    def _query(self, params):
        q = []
        for k, v in params:
            q.append(f"{k}={quote(str(v), safe=SAFE)}")
        if self.client:
            q.append(f"sap-client={quote(self.client, safe='')}")
        if self.lang:
            q.append(f"sap-language={quote(self.lang, safe='')}")
        return "&".join(q)

    def _accept(self):
        return ("application/json;IEEE754Compatible=true" if self.ver == "V4" else "application/json")

    def _send(self, caller, backend, rel, params, audit):
        path = self.path + rel
        qs = self._query(params)
        if qs:
            path += "?" + qs
        try:
            r = backend.request(caller, "GET", path, {"Accept": self._accept()})
        except Exception as e:  # noqa: BLE001 -- the port says what failed
            audit["status"] = 0
            raise BackendError(f"SAP is not reachable: {e}") from None
        audit["status"] = r.status
        if r.status >= 400:
            raise BackendError(sap_error(r))
        try:
            doc = json.loads(r.body or b"{}")
        except ValueError:
            raise BackendError(f"SAP answered {r.status} without JSON.") from None
        return doc, sap_messages(r)

    # search -------------------------------------------------------------
    def _search(self, t, args, caller, backend, audit):
        es = self.m["entity_sets"][t["set"]]
        et = self.m["entity_types"][es["type"]]
        props = et["properties"]
        unknown = set(args) - {"filter", "orderby", "select", "top", "skip", "search"}
        if unknown:
            raise Refused("Unknown arguments: " + ", ".join(sorted(unknown)) + ".")
        filterable = self.filterable(es, t["fields"])
        conds = args.get("filter") or []
        if not isinstance(conds, list) or len(conds) > 20:
            raise Refused("`filter` must be a list of at most 20 conditions.")
        parts, used = [], set()
        for i, c in enumerate(conds):
            if not isinstance(c, dict):
                raise Refused(f"filter[{i}] must be an object with field, op and value.")
            f, op = c.get("field"), c.get("op")
            if f not in filterable:
                raise Refused(f"filter[{i}]: {f!r} cannot be filtered. Filterable: "
                              + ", ".join(filterable) + ".")
            if op not in OPS:
                raise Refused(f"filter[{i}]: unknown op {op!r}; use one of {', '.join(OPS)}.")
            parts.append(self._condition(f, op, c.get("value"), props[f], i))
            used.add(f)
        req = es.get("required_filters") or []
        missing = [f for f in req if f not in used]
        if missing:
            raise Refused("This search needs a filter on " + ", ".join(missing) + ".")
        if es.get("requires_filter") and not parts:
            raise Refused("This search needs at least one filter, for example on "
                          + ", ".join(filterable[:3]) + ".")
        if es.get("draft") and "IsActiveEntity" in props:
            parts.append("IsActiveEntity eq true")
        select = args.get("select") or t["columns"]
        if not isinstance(select, list) or any(s not in t["fields"] for s in select):
            raise Refused("`select` takes only these fields: " + ", ".join(t["fields"]) + ".")
        top = _int_arg(args, "top", self.top_default, 1, self.top_max)
        skip = _int_arg(args, "skip", 0, 0, 10_000_000)
        shown = with_texts(select, t.get("texts") or {})
        params = [("$select", ",".join(shown)), ("$top", top)]
        if skip:
            params.append(("$skip", skip))
        if parts:
            params.append(("$filter", " and ".join(parts)))
        ob = args.get("orderby") or []
        if ob:
            if not isinstance(ob, list) or len(ob) > 5:
                raise Refused("`orderby` must be a list of at most 5 entries.")
            items = []
            for o in ob:
                f = (o or {}).get("field") if isinstance(o, dict) else None
                if f not in t["fields"] or f in es.get("non_sortable", []) or not es.get("sortable", True):
                    raise Refused(f"Cannot sort by {f!r}.")
                items.append(f + (" desc" if o.get("desc") else ""))
            params.append(("$orderby", ",".join(items)))
        term = args.get("search")
        if term:
            if not es.get("searchable"):
                raise Refused("This entity set has no free text search; use filter.")
            term = " ".join(str(term).split())[:200]
            params.append(("$search" if self.ver == "V4" else "search", term))
        params.append(("$count", "true") if self.ver == "V4" else ("$inlinecount", "allpages"))
        doc, msgs = self._send(caller, backend, t["set"], params, audit)
        rows, count, more = _rows(doc, self.ver)
        get_tool = next((n for n, x in self._tools.items() if x["kind"] == "get" and x["set"] == t["set"]), "")
        out_rows, cut_any = [], False
        for r in rows:
            row, cut = _clean(r, shown, self.cut, get_tool)
            cut_any = cut_any or cut
            out_rows.append(row)
        if count is not None:
            more = more or count > skip + len(out_rows)
        payload = {"rows": out_rows, "count": count, "top": top, "skip": skip, "more": bool(more)}
        if cut_any:
            payload["note"] = f"Some texts were cut at {self.cut} characters" + (
                f"; {get_tool} returns them in full." if get_tool else ".")
        if msgs:
            payload["messages"] = msgs
        return self._shaped(payload)

    def _condition(self, f, op, value, prop, i):
        edm = prop.get("type", "")
        label = f"filter[{i}] {f}"
        if op == "in":
            if not isinstance(value, list) or not value or len(value) > IN_MAX:
                raise Refused(f"{label}: `in` takes a list of 1 to {IN_MAX} values.")
            lits = [literals.literal(self.ver, edm, literals.check(edm, v, label)) for v in value]
            return "(" + " or ".join(f"{f} eq {x}" for x in lits) + ")"
        if op in STRING_OPS:
            if edm != "Edm.String":
                raise Refused(f"{label}: `{op}` works on text fields only.")
            lit = literals.literal(self.ver, edm, literals.check(edm, value, label))
            if op == "contains":
                return f"contains({f},{lit})" if self.ver == "V4" else f"substringof({lit},{f}) eq true"
            return f"startswith({f},{lit})" + ("" if self.ver == "V4" else " eq true")
        if value is None and op in ("eq", "ne"):
            return f"{f} {op} null"
        lit = literals.literal(self.ver, edm, literals.check(edm, value, label))
        return f"{f} {op} {lit}"

    # get ----------------------------------------------------------------
    def _key_predicate(self, es, et, args):
        keys = et.get("key", [])
        parts = []
        for k in keys:
            p = et["properties"].get(k, {"type": "Edm.String"})
            if es.get("draft") and k in DRAFT_FIELDS and k not in args:
                parts.append((k, "true"))
                continue
            if args.get(k) in (None, ""):
                raise Refused(f"The key field {k} is required.")
            parts.append((k, literals.literal(self.ver, p["type"], literals.check(p["type"], args[k], k))))
        if len(parts) == 1:
            return "(" + quote(parts[0][1], safe=SAFE) + ")"
        return "(" + ",".join(f"{k}={quote(v, safe=SAFE)}" for k, v in parts) + ")"

    def _get(self, t, args, caller, backend, audit):
        es = self.m["entity_sets"][t["set"]]
        et = self.m["entity_types"][es["type"]]
        allowed = set(et.get("key", [])) | {"expand"}
        unknown = set(args) - allowed
        if unknown:
            raise Refused("Unknown arguments: " + ", ".join(sorted(unknown)) + ".")
        pred = self._key_predicate(es, et, args)
        expand = args.get("expand") or []
        if not isinstance(expand, list) or any(e not in t["navigations"] for e in expand):
            raise Refused("`expand` takes only: " + ", ".join(t["navigations"]) + ".")
        shown = with_texts(t["fields"], t.get("texts") or {})
        params = [("$select", ",".join(shown + list(expand)))]
        if expand:
            params.append(("$expand", ",".join(expand)))
        doc, msgs = self._send(caller, backend, t["set"] + pred, params, audit)
        raw = doc.get("d", doc) if self.ver == "V2" else doc
        row, _ = _clean(raw, shown, 0, "")
        for n in expand:
            row[n] = _nav(raw.get(n), self.ver)
        payload = {"row": row}
        if msgs:
            payload["messages"] = msgs
        return self._shaped(payload)

    # function -----------------------------------------------------------
    def _function(self, t, args, caller, backend, audit):
        op = self.m["operations"][t["op"]]
        spec_props = t["spec"]["inputSchema"].get("properties", {})
        unknown = set(args) - set(spec_props)
        if unknown:
            raise Refused("Unknown arguments: " + ", ".join(sorted(unknown)) + ".")
        for r in t["spec"]["inputSchema"].get("required", []):
            if args.get(r) in (None, ""):
                raise Refused(f"The argument {r} is required.")
        lits = []
        for p in op.get("params", []):
            if p["name"] in args and args[p["name"]] is not None:
                lits.append((p["name"], literals.literal(self.ver, p["type"],
                                                         literals.check(p["type"], args[p["name"]], p["name"]))))
        if self.ver == "V2":
            rel = op["name"]
            params = list(lits)
        else:
            inner = ",".join(f"{k}={quote(v, safe=SAFE)}" for k, v in lits)
            if op.get("bound"):
                es = self.m["entity_sets"][op["binding_set"]]
                et = self.m["entity_types"][es["type"]]
                base = op["binding_set"] + ("" if op.get("binding_many") else self._key_predicate(es, et, args))
                rel = f"{base}/{op['qname']}({inner})"
            else:
                rel = f"{op.get('import') or op['op_name']}({inner})"
            params = []
        doc, msgs = self._send(caller, backend, rel, params, audit)
        raw = doc.get("d", doc) if self.ver == "V2" else doc
        if isinstance(raw, dict) and "results" in raw and isinstance(raw["results"], list):
            value = [_clean(r, None, 0, "")[0] for r in raw["results"]]
        elif isinstance(raw, dict) and "value" in raw and isinstance(raw["value"], list):
            value = [_clean(r, None, 0, "")[0] if isinstance(r, dict) else r for r in raw["value"]]
        elif isinstance(raw, dict):
            value = _clean(raw, None, 0, "")[0]
            if set(value) == {"value"}:
                value = value["value"]
            elif len(value) == 1 and isinstance(next(iter(value.values())), dict) and self.ver == "V2":
                value = _clean(next(iter(value.values())), None, 0, "")[0]
        else:
            value = raw
        payload = {"result": value}
        if msgs:
            payload["messages"] = msgs
        return self._shaped(payload)

    # shaping ------------------------------------------------------------
    def _shaped(self, payload):
        text = json.dumps(payload, ensure_ascii=False)
        if len(text.encode()) > self.cap and isinstance(payload.get("rows"), list):
            rows = payload["rows"]
            while rows and len(json.dumps(payload, ensure_ascii=False).encode()) > self.cap:
                rows.pop()
            payload["more"] = True
            payload["note"] = (payload.get("note", "") + " " if payload.get("note") else "") + (
                f"The answer was cut to {len(rows)} rows to stay below {self.cap // 1024} KB; "
                "use a smaller `top` or fewer fields.")
            text = json.dumps(payload, ensure_ascii=False)
        elif len(text.encode()) > self.cap:
            return _error(f"The answer is larger than {self.cap // 1024} KB; "
                          "ask for fewer fields or related entries.")
        return {"content": [{"type": "text", "text": text}], "structuredContent": payload, "isError": False}


class BackendError(Exception):
    """SAP or the way to SAP refused; the text is a readable sentence."""


def _error(text):
    return {"content": [{"type": "text", "text": text}], "isError": True}


def _int_arg(args, key, default, lo, hi):
    v = args.get(key, default)
    if v in (None, ""):
        return default
    if isinstance(v, bool):
        raise Refused(f"`{key}` must be a whole number.")
    try:
        v = int(v)
    except (TypeError, ValueError):
        raise Refused(f"`{key}` must be a whole number.") from None
    if v < lo or v > hi:
        raise Refused(f"`{key}` must be between {lo} and {hi}.")
    return v


def _rows(doc, ver):
    if ver == "V2":
        d = doc.get("d", {}) if isinstance(doc, dict) else {}
        if isinstance(d, list):
            return d, None, False
        rows = d.get("results", []) if isinstance(d, dict) else []
        count = d.get("__count") if isinstance(d, dict) else None
        more = bool(isinstance(d, dict) and d.get("__next"))
    else:
        rows = doc.get("value", []) if isinstance(doc, dict) else []
        count = doc.get("@odata.count") if isinstance(doc, dict) else None
        more = bool(isinstance(doc, dict) and doc.get("@odata.nextLink"))
    try:
        count = int(count) if count is not None else None
    except (TypeError, ValueError):
        count = None
    return rows if isinstance(rows, list) else [], count, more


def _value(v):
    if isinstance(v, str):
        m = V2_DATE_RE.match(v)
        if m:
            ms = int(m.group(1))
            return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ms / 1000))
    return v


def _clean(raw, fields, cut, get_tool):
    """Only approved fields, no backend links (§10.3: absolute SAP URLs never reach the model)."""
    out, cut_any = {}, False
    if not isinstance(raw, dict):
        return {"value": raw}, False
    for k, v in raw.items():
        if k.startswith("__") or k.startswith("@") or "@odata." in k:
            continue
        if fields is not None and k not in fields:
            continue
        if isinstance(v, dict):
            if "__deferred" in v:
                continue                         # a link to follow, never handed on
            if "results" in v and isinstance(v["results"], list):
                v = [_clean(x, None, cut, get_tool)[0] for x in v["results"][:NAV_ROWS_MAX]]
            else:
                v = _clean(v, None, cut, get_tool)[0]
        elif isinstance(v, list):
            v = [_clean(x, None, cut, get_tool)[0] if isinstance(x, dict) else _value(x)
                 for x in v[:NAV_ROWS_MAX]]
        v = _value(v)
        if cut and isinstance(v, str) and len(v) > cut:
            v = v[:cut] + f"…[cut, {len(v)} chars" + (f", use {get_tool}]" if get_tool else "]")
            cut_any = True
        out[k] = v
    return out, cut_any


def _nav(v, ver):
    if v is None:
        return None
    if isinstance(v, dict) and "results" in v:
        v = v["results"]
    if isinstance(v, list):
        rows = [_clean(r, None, 0, "")[0] for r in v[:NAV_ROWS_MAX]]
        return {"rows": rows, "more": len(v) > NAV_ROWS_MAX}
    if isinstance(v, dict):
        if "__deferred" in v:
            return None
        return _clean(v, None, 0, "")[0]
    return v


def sap_error(r):
    """A readable sentence from an OData error body (V2 or V4, JSON or XML)."""
    text = ""
    body = r.body or b""
    try:
        doc = json.loads(body)
        err = doc.get("error", doc) if isinstance(doc, dict) else {}
        if not isinstance(err, dict):
            err = {"message": str(err)}
        msg = err.get("message")
        if isinstance(msg, dict):
            msg = msg.get("value")
        details = []
        for d in (err.get("details") or (err.get("innererror") or {}).get("errordetails") or []):
            m = (d or {}).get("message")
            if isinstance(m, dict):
                m = m.get("value")
            if m and m != msg:
                details.append(str(m))
        text = str(msg or err.get("error") or "")
        if details:
            text += " (" + "; ".join(details[:3]) + ")"
    except ValueError:
        m = re.search(rb"<message[^>]*>(.*?)</message>", body, re.S)
        if m:
            text = m.group(1).decode("utf-8", "replace")
        else:
            text = body[:300].decode("utf-8", "replace")
    text = " ".join(text.split())[:600]
    who = {401: "SAP did not accept your sign-in", 403: "SAP refused this for you",
           404: "SAP did not find it"}.get(r.status, f"SAP answered {r.status}")
    return f"{who}: {text}" if text else who + "."


def sap_messages(r):
    """V2 `sap-message` header: messages next to a successful answer."""
    raw = r.header("sap-message")
    if not raw:
        return []
    try:
        doc = json.loads(raw)
    except ValueError:
        return []
    out = []
    for m in [doc] + list(doc.get("details") or []):
        if isinstance(m, dict) and m.get("message"):
            out.append({"severity": m.get("severity", ""), "message": str(m["message"])[:300]})
    return out[:10]
