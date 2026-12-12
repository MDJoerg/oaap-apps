"""The curation file: what the administrator approved (RFC-0150 §2.2, default deny).

    {"schema": 1, "revision": 3, "updated_at": "...", "updated_by": "...",
     "model_hash": "<hash of the $metadata it was approved against>",
     "prefix": "",                                    (D4: none by default)
     "sets": {"<Set>": {"search": true, "get": true,
                        "fields": [...],               approved fields (all tools of the set)
                        "columns": [...],              default columns of search (D8)
                        "navigations": [...],          approved for $expand in get
                        "intro": {"search": "", "get": ""}}},   override of the first sentence
     "operations": {"<op name>": {"enabled": true, "intro": ""}}}

Nothing is a tool unless it is in here with `true`. `propose` makes a starting point that
exposes NOTHING (every switch off) but pre-selects fields and columns from the
annotations, so that the administrator only has to switch on.
"""
import json
import re

SCHEMA = 1
HELPER_RE = re.compile(r"(VH|_VH|ValueHelp|SearchHelp|SearchHelps.*|F4)$", re.I)
MAX_FIELDS = 120
MAX_INTRO = 300


def empty():
    return {"schema": SCHEMA, "revision": 0, "updated_at": "", "updated_by": "",
            "model_hash": "", "prefix": "", "sets": {}, "operations": {}}


def load(raw):
    if not raw:
        return empty()
    try:
        cur = json.loads(raw)
    except ValueError:
        return empty()
    if not isinstance(cur, dict) or cur.get("schema") != SCHEMA:
        return empty()
    base = empty()
    base.update({k: cur.get(k, base[k]) for k in base})
    return base


def is_helper(set_name):
    """Value-help sets are helpers, not tools (§2.2)."""
    name = re.sub(r"(Set|Collection)$", "", set_name or "")
    return bool(HELPER_RE.search(name))


def default_columns(model, set_name, n=5):
    """D8: `UI.LineItem` when it exists, else key + title + `n` labelled fields."""
    es = model["entity_sets"][set_name]
    et = model["entity_types"].get(es["type"]) or {}
    props = et.get("properties", {})
    li = [f for f in et.get("line_item", []) if f in props]
    if li:
        return li
    out = list(et.get("key", []))
    title = (et.get("header_info") or {}).get("title")
    if title and title in props and title not in out:
        out.append(title)
    for name, p in props.items():
        if len(out) >= len(et.get("key", [])) + (1 if title else 0) + n:
            break
        if name in out or p.get("hidden") or not p.get("label"):
            continue
        if name in ("IsActiveEntity", "HasDraftEntity", "HasActiveEntity"):
            continue
        out.append(name)
    return out


def proposal_for_set(model, set_name):
    es = model["entity_sets"][set_name]
    et = model["entity_types"].get(es["type"]) or {}
    cols = default_columns(model, set_name)
    fields = list(dict.fromkeys(list(et.get("key", [])) + cols + list(es.get("required_filters", []))))
    title = (et.get("header_info") or {}).get("title")
    if title and title not in fields and title in et.get("properties", {}):
        fields.append(title)
    return {"search": False, "get": False, "fields": fields, "columns": cols,
            "navigations": [], "intro": {"search": "", "get": ""}}


def propose(model):
    """A starting curation: every switch off, fields from the annotations."""
    cur = empty()
    cur["model_hash"] = model["source"]["hash"]
    for name in model["entity_sets"]:
        cur["sets"][name] = proposal_for_set(model, name)
    for name, op in model["operations"].items():
        if is_readable_operation(op):
            cur["operations"][name] = {"enabled": False, "intro": ""}
    return cur


def is_readable_operation(op):
    """Stage 1 offers only reading operations: V4 functions, V2 function imports with GET."""
    return op.get("kind") == "function" and op.get("http_method", "GET") == "GET"


def from_form(model, form, previous, actor, now):
    """A new curation from the page's form fields (dict name → list of values).

    Field names:  set:<Set>:search, set:<Set>:get, field:<Set>:<F>, col:<Set>:<F>,
                  nav:<Set>:<N>, intro:<Set>:search|get, op:<Op>, opintro:<Op>, prefix.
    Only names the model knows are taken; anything else is ignored."""
    def on(key):
        return (form.get(key) or [""])[0] in ("1", "on", "true", "yes")

    def text(key, limit=MAX_INTRO):
        return " ".join((form.get(key) or [""])[0].split())[:limit]

    cur = empty()
    cur["revision"] = int(previous.get("revision") or 0) + 1
    cur["updated_at"] = now
    cur["updated_by"] = actor
    cur["model_hash"] = model["source"]["hash"]
    prefix = re.sub(r"[^a-z0-9_]", "", text("prefix", 20).lower())
    cur["prefix"] = prefix
    for name, es in model["entity_sets"].items():
        et = model["entity_types"].get(es["type"]) or {}
        props = et.get("properties", {})
        navs = et.get("navigation", {})
        fields = [f for f in props if on(f"field:{name}:{f}")][:MAX_FIELDS]
        for k in et.get("key", []):          # a get needs its key; a key is never secret here
            if k not in fields:
                fields.insert(0, k)
        cols = [f for f in fields if on(f"col:{name}:{f}")]
        cur["sets"][name] = {
            "search": on(f"set:{name}:search"), "get": on(f"set:{name}:get"),
            "fields": fields, "columns": cols or fields[:8],
            "navigations": [n for n in navs if on(f"nav:{name}:{n}")],
            "intro": {"search": text(f"intro:{name}:search"), "get": text(f"intro:{name}:get")}}
    for name, op in model["operations"].items():
        if is_readable_operation(op):
            cur["operations"][name] = {"enabled": on(f"op:{name}"), "intro": text(f"opintro:{name}")}
    return cur


def dump(cur):
    return json.dumps(cur, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8")


def enabled_count(cur):
    n = sum(int(bool(s.get("search"))) + int(bool(s.get("get"))) for s in cur.get("sets", {}).values())
    return n + sum(1 for o in cur.get("operations", {}).values() if o.get("enabled"))
