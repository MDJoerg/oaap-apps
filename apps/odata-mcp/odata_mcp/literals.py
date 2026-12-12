"""Typed values → OData literals, per dialect (RFC-0150 §2.4, §6 "no query injection").

A value from a model is never pasted into a URL as it came. It is checked against the
EDM type of an APPROVED field and then written in the syntax of V2 or V4. Anything that
does not fit is refused with a sentence the model can read.
"""
import re

INTS = ("Edm.Int16", "Edm.Int32", "Edm.Int64", "Edm.Byte", "Edm.SByte")
FLOATS = ("Edm.Double", "Edm.Single")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DT_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2}(?:\.\d{1,7})?)?)(Z|[+-]\d{2}:\d{2})?$")
TIME_RE = re.compile(r"^(\d{2}):(\d{2})(?::(\d{2}))?$")
DUR_RE = re.compile(r"^PT(\d{1,2}H)?(\d{1,2}M)?(\d{1,2}S)?$")
GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
DEC_RE = re.compile(r"^-?\d{1,31}(\.\d{1,31})?$")


class BadValue(ValueError):
    """A value that does not fit its field. The text is a sentence for the model."""


def _q(s):
    return "'" + s.replace("'", "''") + "'"


def check(edm, value, field="value"):
    """Normalizes a JSON value for an EDM type. Returns a canonical Python value."""
    if value is None:
        return None
    if edm == "Edm.String":
        if isinstance(value, (dict, list)):
            raise BadValue(f"{field}: a text is expected.")
        return str(value)
    if edm == "Edm.Boolean":
        if isinstance(value, bool):
            return value
        if str(value).lower() in ("true", "false"):
            return str(value).lower() == "true"
        raise BadValue(f"{field}: true or false is expected.")
    if edm in INTS:
        if isinstance(value, bool):
            raise BadValue(f"{field}: a whole number is expected.")
        try:
            iv = int(str(value).strip())
        except ValueError:
            raise BadValue(f"{field}: a whole number is expected.") from None
        return iv
    if edm == "Edm.Decimal":
        s = str(value).strip()
        if isinstance(value, bool) or not DEC_RE.match(s):
            raise BadValue(f"{field}: a number is expected (as text, e.g. \"12.50\").")
        return s
    if edm in FLOATS:
        s = str(value).strip()
        if isinstance(value, bool) or not _is_float(s):
            raise BadValue(f"{field}: a number is expected.")
        return s
    if edm == "Edm.Guid":
        s = str(value).strip()
        if not GUID_RE.match(s):
            raise BadValue(f"{field}: a UUID like 0a1b2c3d-0000-1111-2222-333344445555 is expected.")
        return s.lower()
    if edm == "Edm.Date":
        s = str(value).strip()
        if DATE_RE.match(s):
            return s
        m = DT_RE.match(s)
        if m:
            return m.group(1)
        raise BadValue(f"{field}: a date like 2026-12-01 is expected.")
    if edm in ("Edm.DateTime", "Edm.DateTimeOffset"):
        s = str(value).strip()
        if DATE_RE.match(s):
            return s + "T00:00:00"
        m = DT_RE.match(s)
        if not m:
            raise BadValue(f"{field}: a date or time like 2026-12-01 or 2026-12-01T08:30:00 is expected.")
        t = m.group(2) if m.group(2).count(":") == 2 else m.group(2) + ":00"
        return f"{m.group(1)}T{t}{m.group(3) or ''}"
    if edm in ("Edm.Time", "Edm.TimeOfDay"):
        s = str(value).strip()
        m = TIME_RE.match(s)
        if m:
            return f"{m.group(1)}:{m.group(2)}:{m.group(3) or '00'}"
        m = DUR_RE.match(s)
        if m and any(m.groups()):
            h, mi, se = (int((g or "0")[:-1] or 0) for g in m.groups())
            return f"{h:02d}:{mi:02d}:{se:02d}"
        raise BadValue(f"{field}: a time like 08:30:00 is expected.")
    raise BadValue(f"{field}: the type {edm} cannot be used in a filter.")


FLOAT_RE = re.compile(r"^-?\d{1,31}(\.\d{1,31})?([eE][+-]?\d{1,3})?$")


def _is_float(s):
    return bool(FLOAT_RE.match(s))


def literal(version, edm, value):
    """A checked value (see check) as a literal of the dialect."""
    if value is None:
        return "null"
    if edm == "Edm.String":
        return _q(value)
    if edm == "Edm.Boolean":
        return "true" if value else "false"
    if version == "V2":
        if edm == "Edm.Int64":
            return f"{value}L"
        if edm in INTS:
            return str(value)
        if edm == "Edm.Decimal":
            return f"{value}M"
        if edm == "Edm.Double":
            return f"{value}d"
        if edm == "Edm.Single":
            return f"{value}f"
        if edm == "Edm.Guid":
            return f"guid'{value}'"
        if edm == "Edm.DateTime":
            return "datetime'" + value.rstrip("Z")[:19] + "'"
        if edm == "Edm.DateTimeOffset":
            v = value if value.endswith("Z") or "+" in value[10:] or "-" in value[10:] else value + "Z"
            return f"datetimeoffset'{v}'"
        if edm in ("Edm.Time", "Edm.TimeOfDay"):
            h, m, s = value.split(":")
            return f"time'PT{h}H{m}M{s}S'"
        if edm == "Edm.Date":
            return f"datetime'{value}T00:00:00'"
    else:
        if edm in INTS or edm == "Edm.Decimal" or edm in FLOATS:
            return str(value)
        if edm == "Edm.Guid":
            return value
        if edm == "Edm.Date":
            return value
        if edm in ("Edm.DateTimeOffset", "Edm.DateTime"):
            return value if (value.endswith("Z") or "+" in value[10:] or "-" in value[10:]) else value + "Z"
        if edm in ("Edm.TimeOfDay", "Edm.Time"):
            return value
    raise BadValue(f"The type {edm} cannot be written as a literal.")


def json_schema(prop):
    """The JSON schema of one property for an input schema (RFC-0150 §2.3, D9)."""
    t = prop.get("type", "")
    desc = prop.get("label") or ""
    if t == "Edm.String":
        s = {"type": "string"}
        if prop.get("max_length"):
            s["maxLength"] = prop["max_length"]
    elif t == "Edm.Boolean":
        s = {"type": "boolean"}
    elif t in INTS:
        s = {"type": "integer"}
    elif t == "Edm.Decimal":
        s = {"type": "string", "pattern": r"^-?\d+(\.\d+)?$"}
        sc = prop.get("scale")
        if sc not in (None, "", "variable", "floating"):
            desc = (desc + f" (decimal as text, {sc} decimal places)").strip()
        else:
            desc = (desc + " (decimal as text)").strip()
    elif t in FLOATS:
        s = {"type": "number"}
    elif t == "Edm.Guid":
        s = {"type": "string", "format": "uuid"}
    elif t == "Edm.Date":
        s = {"type": "string", "format": "date"}
    elif t in ("Edm.DateTime", "Edm.DateTimeOffset"):
        s = {"type": "string", "format": "date-time"}
    elif t in ("Edm.Time", "Edm.TimeOfDay"):
        s = {"type": "string", "description": "HH:MM:SS"}
    else:
        s = {"type": "string"}
    if desc:
        s["description"] = desc
    return s
