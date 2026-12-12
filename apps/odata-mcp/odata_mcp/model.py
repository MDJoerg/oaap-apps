"""`$metadata` (V2 or V4) → one normalized service model (RFC-0150 §3).

    model = parse(xml_bytes, annotation_docs=[...], service_path="/sap/...", language="EN")

`annotation_docs` are extra annotation documents merged BEFORE the service's own
`$metadata`, which wins on conflict: for V2 the gateway's annotation models from the
catalog (§3.2, stage 0 item 3: 31 of 110 V2 services on a4h keep their UI annotations
only there).

The model is plain JSON (dicts, lists, strings, numbers, booleans):

    {"source":       {"version": "V2"|"V4", "service_path", "hash", "namespaces", "language",
                      "annotation_models": int},
     "entity_types": {"<Type>": {"name", "qname", "key": [...], "label",
                                 "properties": {"<P>": {...}}, "navigation": {"<N>": {...}},
                                 "line_item": [...], "header_info": {...},
                                 "selection_fields": [...], "annotations": {...}}},
     "complex_types": {"<Type>": {"name", "properties": {...}}},
     "entity_sets":  {"<Set>": {"name", "type", "label", "insertable", "updatable",
                                "deletable", "filterable", "sortable", "searchable",
                                "requires_filter", "required_filters", "non_filterable",
                                "non_sortable", "draft", "navigation_bindings"}},
     "operations":   {"<Op>": {"name", "qname", "kind": "function"|"action",
                               "bound": bool, "binding_set", "binding_many",
                               "http_method", "params": [...], "returns": {...},
                               "label", "available"}}}

Names in the model are LOCAL (no namespace). Annotation terms are canonical short
names (`UI.LineItem`, `Common.Label`, `Capabilities.FilterRestrictions`, ...), no
matter which alias the document used (`SAP__common`, `com.sap.vocabularies.UI.v1`).

What the parser does not do (§3.2): evaluate path expressions, merge Fiori app files.
"""
import hashlib
import xml.etree.ElementTree as ET

NS_EDMX_V4 = "http://docs.oasis-open.org/odata/ns/edmx"
NS_EDM_V4 = "http://docs.oasis-open.org/odata/ns/edm"
NS_SAP = "http://www.sap.com/Protocols/SAPData"
NS_M = "http://schemas.microsoft.com/ado/2007/08/dataservices/metadata"
EDM_V2 = ("http://schemas.microsoft.com/ado/2008/09/edm",
          "http://schemas.microsoft.com/ado/2009/11/edm",
          "http://schemas.microsoft.com/ado/2007/05/edm",
          "http://schemas.microsoft.com/ado/2006/04/edm")

# vocabulary namespace → canonical short name
VOCABULARIES = {
    "com.sap.vocabularies.UI.v1": "UI",
    "com.sap.vocabularies.Common.v1": "Common",
    "com.sap.vocabularies.Communication.v1": "Communication",
    "com.sap.vocabularies.PersonalData.v1": "PersonalData",
    "com.sap.vocabularies.Analytics.v1": "Analytics",
    "com.sap.vocabularies.CodeList.v1": "CodeList",
    "com.sap.vocabularies.Session.v1": "Session",
    "com.sap.vocabularies.HTML5.v1": "HTML5",
    "Org.OData.Core.V1": "Core",
    "Org.OData.Capabilities.V1": "Capabilities",
    "Org.OData.Measures.V1": "Measures",
    "Org.OData.Validation.V1": "Validation",
    "Org.OData.Aggregation.V1": "Aggregation",
}
SHORT = set(VOCABULARIES.values())

SCALAR_ATTRS = ("String", "Bool", "Int", "Decimal", "Float", "Date", "DateTimeOffset",
                "TimeOfDay", "Duration", "Guid", "EnumMember", "Path", "PropertyPath",
                "NavigationPropertyPath", "AnnotationPath")
PATH_KINDS = ("Path", "PropertyPath", "NavigationPropertyPath", "AnnotationPath")


class MetadataError(ValueError):
    """The document is not a `$metadata` this parser understands. The text is a sentence."""


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _ns(tag):
    return tag[1:].split("}", 1)[0] if tag.startswith("{") else ""


def _bool(v, default=None):
    if v is None:
        return default
    return str(v).strip().lower() == "true"


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _strip_ns(name):
    """'com.sap.x.v0001.IncidentType' → 'IncidentType'; 'Collection(ns.T)' → 'T' (many)."""
    name = (name or "").strip()
    many = name.startswith("Collection(") and name.endswith(")")
    if many:
        name = name[len("Collection("):-1]
    if name.startswith("Edm."):
        return name, many
    return name.rsplit(".", 1)[-1], many


# ---------------------------------------------------------------- annotations
class _Aliases:
    """Resolves aliases and namespaces of one document to canonical short names."""

    def __init__(self, root):
        self.vocab = {}       # alias or namespace → short ("SAP__common" → "Common")
        self.schemas = set()  # aliases and namespaces of the service's own schemas
        for inc in root.iter():
            if _local(inc.tag) == "Include":
                ns, alias = inc.get("Namespace", ""), inc.get("Alias", "")
                short = VOCABULARIES.get(ns)
                if short:
                    self.vocab[ns] = short
                    if alias:
                        self.vocab[alias] = short
        for ns, short in VOCABULARIES.items():
            self.vocab.setdefault(ns, short)
        for s in root.iter():
            if _local(s.tag) == "Schema":
                for k in ("Namespace", "Alias"):
                    if s.get(k):
                        self.schemas.add(s.get(k))

    def term(self, raw):
        raw = (raw or "").strip()
        if "." not in raw:
            return raw
        prefix, name = raw.rsplit(".", 1)
        short = self.vocab.get(prefix)
        if short:
            return f"{short}.{name}"
        if prefix in SHORT:
            return raw
        return raw

    def local(self, raw):
        """A qualified name of the service ('SAP__self.IncidentType') → 'IncidentType'."""
        raw = (raw or "").strip()
        for p in sorted(self.schemas, key=len, reverse=True):
            if raw.startswith(p + "."):
                return raw[len(p) + 1:]
        return raw.rsplit(".", 1)[-1] if "." in raw and "(" not in raw else raw

    def enum(self, raw):
        """'SAP__UI.TextArrangementType/TextOnly' → 'UI.TextArrangementType/TextOnly'."""
        out = []
        for part in (raw or "").split():
            head, _, member = part.partition("/")
            out.append(self.term(head) + ("/" + member if member else ""))
        return " ".join(out)


def _value(el, al):
    """One annotation value as plain JSON: scalars, {'$Path': ...}, lists, records."""
    for a in SCALAR_ATTRS:
        if el.get(a) is not None and _local(el.tag) in ("Annotation", "PropertyValue"):
            return _scalar(a, el.get(a), al)
    kids = [k for k in el if _local(k.tag) != "Annotation"]
    if not kids:
        txt = (el.text or "").strip()
        return True if _local(el.tag) == "Annotation" and not txt else txt
    k = kids[0]
    return _element(k, al)


def _scalar(kind, raw, al):
    if kind == "Bool":
        return _bool(raw)
    if kind == "Int":
        return _int(raw)
    if kind in PATH_KINDS:
        return {"$" + kind: raw}
    if kind == "EnumMember":
        return {"$EnumMember": al.enum(raw)}
    return raw


def _element(k, al):
    name = _local(k.tag)
    if name == "Collection":
        return [_element(c, al) for c in k if _local(c.tag) != "Annotation"]
    if name == "Record":
        rec = {}
        if k.get("Type"):
            rec["$Type"] = al.term(k.get("Type"))
        for pv in k:
            if _local(pv.tag) == "PropertyValue":
                rec[pv.get("Property")] = _value(pv, al)
        return rec
    if name in SCALAR_ATTRS:
        return _scalar(name, (k.text or "").strip(), al)
    if name in ("Null",):
        return None
    if name in ("If", "Apply", "And", "Or", "Not", "Eq", "Ne"):
        return {"$Expr": name}       # kept as a marker, never evaluated (§3.2)
    return (k.text or "").strip()


def _read_annotation(a, al):
    term = al.term(a.get("Term"))
    q = a.get("Qualifier")
    return (term + ("#" + q if q else "")), _value(a, al)


def _inline(el, al):
    """Annotations written directly inside an element (V4 style)."""
    out = {}
    for a in el:
        if _local(a.tag) == "Annotation":
            k, v = _read_annotation(a, al)
            out[k] = v
    return out


def _target_key(target, al, container):
    """'SAP__self.Container/Incident' → 'set:Incident'; 'ns.T/P' → 'type:T/P';
    'ns.act(ns.T)' → 'op:act'; 'ns.T' → 'type:T'."""
    t = (target or "").strip()
    head, _, rest = t.partition("/")
    if "(" in head:
        return "op:" + al.local(head.split("(", 1)[0]) + (("/" + rest) if rest else "")
    h = al.local(head)
    if container and h == container:
        return "set:" + rest if rest else "container"
    return "type:" + h + (("/" + rest) if rest else "")


def _annotation_blocks(root, al, container, into):
    for blk in root.iter():
        if _local(blk.tag) != "Annotations":
            continue
        key = _target_key(blk.get("Target"), al, container)
        slot = into.setdefault(key, {})
        for a in blk:
            if _local(a.tag) == "Annotation":
                k, v = _read_annotation(a, al)
                slot[k] = v


# ---------------------------------------------------------------- parse
def parse(xml_bytes, annotation_docs=(), service_path="", language=""):
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        raise MetadataError(f"Die Metadaten sind kein lesbares XML ({e}).") from None
    if _local(root.tag) != "Edmx":
        raise MetadataError("Das ist kein OData-$metadata (kein edmx:Edmx).")
    version = root.get("Version", "")
    if version.startswith("4"):
        ver = "V4"
    elif version.startswith("1"):
        ver = "V2"
    else:
        raise MetadataError(f"Unbekannte OData-Version {version!r}.")
    al = _Aliases(root)

    # 1. structure
    schemas = [s for s in root.iter() if _local(s.tag) == "Schema"]
    if not schemas:
        raise MetadataError("Die Metadaten enthalten kein Schema.")
    container_el = next((c for c in root.iter() if _local(c.tag) == "EntityContainer"), None)
    container = container_el.get("Name") if container_el is not None else ""

    annotations = {}
    for doc in annotation_docs or ():          # merged first: the service wins below
        try:
            other = ET.fromstring(doc)
        except ET.ParseError:
            continue
        oal = _Aliases(other)
        oal.schemas |= al.schemas
        _annotation_blocks(other, oal, container, annotations)
    _annotation_blocks(root, al, container, annotations)

    associations = {}
    if ver == "V2":
        for s in schemas:
            for asc in s:
                if _local(asc.tag) == "Association":
                    ends = {e.get("Role"): (al.local(e.get("Type")), e.get("Multiplicity"))
                            for e in asc if _local(e.tag) == "End"}
                    associations[al.local(asc.get("Name") if "." not in (asc.get("Name") or "")
                                          else asc.get("Name"))] = ends
                    associations[asc.get("Name")] = ends

    entity_types, complex_types = {}, {}
    for s in schemas:
        for t in s:
            kind = _local(t.tag)
            if kind not in ("EntityType", "ComplexType"):
                continue
            name = t.get("Name")
            et = {"name": name, "qname": f"{s.get('Namespace')}.{name}", "properties": {},
                  "navigation": {}, "key": [], "annotations": {}}
            et["annotations"].update(annotations.get("type:" + name, {}))
            et["annotations"].update(_inline(t, al))
            for c in t:
                ck = _local(c.tag)
                if ck == "Key":
                    et["key"] = [r.get("Name") for r in c if _local(r.tag) == "PropertyRef"]
                elif ck == "Property":
                    et["properties"][c.get("Name")] = _property(c, name, ver, al, annotations)
                elif ck == "NavigationProperty":
                    et["navigation"][c.get("Name")] = _navigation(c, ver, al, associations)
            _type_ui(et)
            (entity_types if kind == "EntityType" else complex_types)[name] = et

    entity_sets, operations = {}, {}
    if container_el is not None:
        for c in container_el:
            ck = _local(c.tag)
            if ck == "EntitySet":
                es = _entity_set(c, ver, al, annotations, entity_types)
                entity_sets[es["name"]] = es
            elif ck == "FunctionImport" and ver == "V2":
                op = _function_import_v2(c, al, annotations)
                operations[op["name"]] = op

    if ver == "V4":
        imports = {}
        if container_el is not None:
            for c in container_el:
                if _local(c.tag) in ("FunctionImport", "ActionImport"):
                    target = c.get("Function") or c.get("Action")
                    imports[al.local(target)] = {"import": c.get("Name"),
                                                 "entity_set": c.get("EntitySet") or ""}
        for s in schemas:
            for f in s:
                if _local(f.tag) in ("Function", "Action"):
                    op = _operation_v4(f, s, al, annotations, entity_sets, imports)
                    if op:
                        operations[op["name"]] = op

    for es in entity_sets.values():
        _set_restrictions(es, entity_types.get(es["type"]), ver)

    digest = hashlib.sha256(bytes(xml_bytes) + b"".join(
        hashlib.sha256(bytes(d)).digest() for d in (annotation_docs or ()))).hexdigest()
    return {
        "source": {"version": ver, "service_path": service_path, "hash": digest,
                   "namespaces": sorted(s.get("Namespace") for s in schemas if s.get("Namespace")),
                   "language": language, "container": container,
                   "annotation_models": len(annotation_docs or ())},
        "entity_types": entity_types,
        "complex_types": complex_types,
        "entity_sets": entity_sets,
        "operations": operations,
    }


def _property(c, type_name, ver, al, annotations):
    name = c.get("Name")
    ann = dict(annotations.get(f"type:{type_name}/{name}", {}))
    ann.update(_inline(c, al))
    p = {"name": name, "type": c.get("Type", ""), "nullable": _bool(c.get("Nullable"), True),
         "max_length": _int(c.get("MaxLength")), "precision": _int(c.get("Precision")),
         "scale": c.get("Scale")}
    if ver == "V2":
        sap = lambda k: c.get(f"{{{NS_SAP}}}{k}")  # noqa: E731
        p["label"] = sap("label") or ann.get("Common.Label") or ""
        p["quick_info"] = sap("quickinfo") or ann.get("Common.QuickInfo") or ""
        p["filterable"] = _bool(sap("filterable"), True)
        p["sortable"] = _bool(sap("sortable"), True)
        p["creatable"] = _bool(sap("creatable"), True)
        p["updatable"] = _bool(sap("updatable"), True)
        p["required_in_filter"] = _bool(sap("required-in-filter"), False)
        p["upper_case"] = (sap("display-format") or "").lower() == "uppercase" or bool(
            ann.get("Common.IsUpperCase"))
        p["text"] = sap("text") or _path(ann.get("Common.Text"))
        p["value_list"] = sap("value-list") or ("standard" if ann.get("Common.ValueList") else "")
        p["fixed_values"] = (sap("value-list") == "fixed-values") or bool(
            ann.get("Common.ValueListWithFixedValues"))
        p["computed"] = bool(ann.get("Core.Computed"))
        p["immutable"] = bool(ann.get("Core.Immutable"))
    else:
        p["label"] = ann.get("Common.Label") or ""
        p["quick_info"] = ann.get("Common.QuickInfo") or ""
        p["filterable"] = True      # set-level FilterRestrictions decide (_set_restrictions)
        p["sortable"] = True
        p["required_in_filter"] = False
        p["upper_case"] = bool(ann.get("Common.IsUpperCase"))
        p["text"] = _path(ann.get("Common.Text"))
        p["value_list"] = "standard" if (ann.get("Common.ValueList") or ann.get(
            "Common.ValueListReferences") or ann.get("Common.ValueListMapping")) else ""
        p["fixed_values"] = bool(ann.get("Common.ValueListWithFixedValues"))
        p["computed"] = bool(ann.get("Core.Computed"))
        p["immutable"] = bool(ann.get("Core.Immutable"))
    if not isinstance(p["label"], str):
        p["label"] = ""
    if not isinstance(p["quick_info"], str):
        p["quick_info"] = ""
    p["multi_line"] = bool(ann.get("UI.MultiLineText"))
    p["hidden"] = ann.get("UI.Hidden") is True
    p["field_control"] = ann.get("Common.FieldControl")
    return p


def _path(v):
    if isinstance(v, dict):
        return v.get("$Path") or v.get("$PropertyPath") or ""
    return v if isinstance(v, str) else ""


def _navigation(c, ver, al, associations):
    if ver == "V4":
        target, many = _strip_ns(c.get("Type"))
        return {"name": c.get("Name"), "target": target, "many": many,
                "containment": _bool(c.get("ContainsTarget"), False)}
    rel = c.get("Relationship") or ""
    ends = associations.get(rel) or associations.get(al.local(rel)) or {}
    target, mult = ends.get(c.get("ToRole"), ("", ""))
    return {"name": c.get("Name"), "target": target, "many": mult == "*", "containment": False}


def _records_paths(items, key="Value"):
    out = []
    for r in items or []:
        if isinstance(r, dict) and r.get("$Type", "UI.DataField") in ("UI.DataField",
                                                                      "UI.DataFieldWithUrl"):
            p = _path(r.get(key))
            if p and "/" not in p:
                out.append(p)
    return out


def _type_ui(et):
    a = et["annotations"]
    et["label"] = a.get("Common.Label") if isinstance(a.get("Common.Label"), str) else ""
    et["line_item"] = _records_paths(a.get("UI.LineItem")) if isinstance(
        a.get("UI.LineItem"), list) else []
    hi = a.get("UI.HeaderInfo") if isinstance(a.get("UI.HeaderInfo"), dict) else {}
    title = hi.get("Title") if isinstance(hi.get("Title"), dict) else {}
    et["header_info"] = {"type_name": hi.get("TypeName") if isinstance(hi.get("TypeName"), str) else "",
                         "type_name_plural": hi.get("TypeNamePlural")
                         if isinstance(hi.get("TypeNamePlural"), str) else "",
                         "title": _path(title.get("Value"))}
    sf = a.get("UI.SelectionFields")
    et["selection_fields"] = [_path(x) for x in sf if _path(x)] if isinstance(sf, list) else []
    sk = a.get("Common.SemanticKey")
    et["semantic_key"] = [_path(x) for x in sk if _path(x)] if isinstance(sk, list) else []


def _entity_set(c, ver, al, annotations, entity_types):
    name = c.get("Name")
    ann = dict(annotations.get("set:" + name, {}))
    ann.update(_inline(c, al))
    tname, _ = _strip_ns(c.get("EntityType"))
    es = {"name": name, "type": tname, "annotations": ann,
          "navigation_bindings": {b.get("Path"): b.get("Target") for b in c
                                  if _local(b.tag) == "NavigationPropertyBinding"}}
    if ver == "V2":
        sap = lambda k: c.get(f"{{{NS_SAP}}}{k}")  # noqa: E731
        es["label"] = sap("label") or ""
        es["insertable"] = _bool(sap("creatable"), True)
        es["updatable"] = _bool(sap("updatable"), True)
        es["deletable"] = _bool(sap("deletable"), True)
        es["searchable"] = _bool(sap("searchable"), False)
        es["requires_filter"] = _bool(sap("requires-filter"), False)
        es["addressable"] = _bool(sap("addressable"), True)
    else:
        es["label"] = ""
        es["insertable"] = es["updatable"] = es["deletable"] = True
        es["searchable"] = False
        es["requires_filter"] = False
        es["addressable"] = True
    return es


def _set_restrictions(es, et, ver):
    ann = es["annotations"]
    props = (et or {}).get("properties", {})
    fr = ann.get("Capabilities.FilterRestrictions") if isinstance(
        ann.get("Capabilities.FilterRestrictions"), dict) else {}
    sr = ann.get("Capabilities.SortRestrictions") if isinstance(
        ann.get("Capabilities.SortRestrictions"), dict) else {}
    se = ann.get("Capabilities.SearchRestrictions") if isinstance(
        ann.get("Capabilities.SearchRestrictions"), dict) else {}
    paths = lambda v: [_path(x) for x in v if _path(x)] if isinstance(v, list) else []  # noqa
    es["filterable"] = fr.get("Filterable", True) is not False
    es["sortable"] = sr.get("Sortable", True) is not False
    non_f = set(paths(fr.get("NonFilterableProperties")))
    non_s = set(paths(sr.get("NonSortableProperties")))
    req = paths(fr.get("RequiredProperties"))
    if fr.get("RequiresFilter") is True:
        es["requires_filter"] = True
    if ver == "V2":
        non_f |= {n for n, p in props.items() if not p.get("filterable", True)}
        non_s |= {n for n, p in props.items() if not p.get("sortable", True)}
        req += [n for n, p in props.items() if p.get("required_in_filter") and n not in req]
    if "Searchable" in se:
        es["searchable"] = se.get("Searchable") is True
    for k, flag in (("Capabilities.InsertRestrictions", "Insertable"),
                    ("Capabilities.UpdateRestrictions", "Updatable"),
                    ("Capabilities.DeleteRestrictions", "Deletable")):
        r = ann.get(k)
        if isinstance(r, dict) and r.get(flag) is False:
            es[flag.lower()] = False
    es["non_filterable"] = sorted(non_f)
    es["non_sortable"] = sorted(non_s)
    es["required_filters"] = req
    es["draft"] = bool(ann.get("Common.DraftRoot") or ann.get("Common.DraftNode")) or (
        "IsActiveEntity" in props and "HasDraftEntity" in props)
    if not es["label"] and et:
        es["label"] = et.get("header_info", {}).get("type_name_plural") or et.get("label") or ""


def _param(p, al):
    t, many = _strip_ns(p.get("Type"))
    out = {"name": p.get("Name"), "type": t, "many": many,
           "nullable": _bool(p.get("Nullable"), True), "max_length": _int(p.get("MaxLength")),
           "precision": _int(p.get("Precision")), "scale": p.get("Scale"),
           "label": p.get(f"{{{NS_SAP}}}label") or ""}
    inl = _inline(p, al)
    if not out["label"] and isinstance(inl.get("Common.Label"), str):
        out["label"] = inl["Common.Label"]
    return out


def _function_import_v2(c, al, annotations):
    name = c.get("Name")
    method = (c.get(f"{{{NS_M}}}HttpMethod") or "GET").upper()
    rt = c.get("ReturnType")
    rtype, many = _strip_ns(rt) if rt else ("", False)
    action_for = c.get(f"{{{NS_SAP}}}action-for") or ""
    ann = dict(annotations.get("op:" + name, {}))
    return {"name": name, "op_name": name, "qname": name,
            "kind": "function" if method == "GET" else "action",
            "bound": False, "binding_set": "", "binding_many": False,
            "action_for": al.local(action_for) if action_for else "",
            "http_method": method,
            "params": [_param(p, al) for p in c if _local(p.tag) == "Parameter"],
            "returns": {"type": rtype, "many": many, "entity_set": c.get("EntitySet") or ""},
            "label": c.get(f"{{{NS_SAP}}}label") or (ann.get("Common.Label")
                                                     if isinstance(ann.get("Common.Label"), str)
                                                     else ""),
            "available": True}


def _operation_v4(f, schema, al, annotations, entity_sets, imports):
    name = f.get("Name")
    kind = "function" if _local(f.tag) == "Function" else "action"
    bound = _bool(f.get("IsBound"), False)
    params = [_param(p, al) for p in f if _local(p.tag) == "Parameter"]
    binding_type, binding_many, binding_set = "", False, ""
    if bound:
        if not params:
            return None
        b = params.pop(0)
        binding_type, binding_many = b["type"], b["many"]
        binding_set = next((n for n, s in entity_sets.items() if s["type"] == binding_type), "")
    elif name not in imports:
        return None                      # an unbound operation without import is unreachable
    rt = next((r for r in f if _local(r.tag) == "ReturnType"), None)
    rtype, many = _strip_ns(rt.get("Type")) if rt is not None else ("", False)
    key = name if not bound else f"{name}({binding_type})"
    ann = {}
    for k, v in annotations.items():
        if k == "op:" + name or k == f"op:{name}" or k.startswith(f"op:{name}/"):
            ann.update(v)
    ann.update(_inline(f, al))
    avail = ann.get("Core.OperationAvailable", True)
    op = {"name": key if key not in ("",) else name, "op_name": name,
          "qname": f"{schema.get('Namespace')}.{name}", "kind": kind, "bound": bound,
          "binding_type": binding_type, "binding_set": binding_set,
          "binding_many": binding_many, "http_method": "GET" if kind == "function" else "POST",
          "import": (imports.get(name) or {}).get("import", ""),
          "params": params, "returns": {"type": rtype, "many": many,
                                        "entity_set": (imports.get(name) or {}).get("entity_set", "")},
          "label": ann.get("Common.Label") if isinstance(ann.get("Common.Label"), str) else "",
          "available": avail if isinstance(avail, bool) else "dynamic"}
    return op
