"""KI-Punkte im Chat (RFC-0155 Stufe 2), ohne Netz.

Das KI-Gateway nennt je Antwort `usage.oaap_points` und den Satz im Kopf
`X-OAAP-Points-Rate`, in `/v1/models` je Modellname die Spanne
`oaap_points_in/out` (schwerstes Ziel) und `_min` (leichtestes). Der Chat
rechnet nichts nach und schätzt nichts: Was das Gateway nicht nennt, heißt
„ohne Punkte“.

Was der Chat selbst führt, ist der Verbrauch **je Person** („Mein Verbrauch“,
§7): Das Gateway kennt die Person nicht (RFC-0104) und soll sie nicht kennen.
Die Datei liegt unter `people/<Person>/verbrauch.json` und wird nur für diese
Person gelesen -- keine Tür nennt eine fremde Person (§9, D8).
"""
import json
import math
import os
import threading
from datetime import datetime

POINTS_MAX = 1_000_000_000        # eine Zahl darüber ist keine Aussage, sondern ein Fehler
TYPICAL_IN, TYPICAL_OUT = 500, 500   # D2: eine typische Antwort
SAVING_RATIO = 0.5                # „deutlich weniger“: höchstens die Hälfte (§7, D10)
KEEP_DAYS = 400
LEDGER = "verbrauch.json"         # passt nicht auf CONV, ist also kein Gespräch
_LOCK = threading.Lock()
LIGHT_RANK = {"green": 0, "yellow": 1, "red": 2}


def number(v):
    """Eine Zahl vom Gateway, die man zeigen darf -- sonst None (nie bool, nie negativ, nie NaN)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if not math.isfinite(v) or v < 0 or v > POINTS_MAX:
        return None
    return round(float(v), 2)


def tokens(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= POINTS_MAX else None


def short(v):
    """2.0 → 2, 1.257 → 1.26 (für JSON)."""
    if v is None:
        return None
    v = round(float(v), 2)
    return int(v) if v.is_integer() else v


def parse_rate(header):
    """`in=1.5, out=6, factor=1` → {"in": 1.5, "out": 6, "factor": 1} oder None."""
    out = {}
    for part in str(header or "").split(","):
        k, _, v = part.strip().partition("=")
        try:
            n = number(float(v))
        except ValueError:
            return None
        if k in ("in", "out", "factor") and n is not None:
            out[k] = short(n)
    return out if set(out) == {"in", "out", "factor"} else None


def usage_of(reply, rate_header=""):
    """Was eine Antwort über ihren Verbrauch sagt: {in, out, points, factor} oder None.

    None heißt: das Gateway nannte gar nichts (keine `usage`). `points: None` heißt
    „ohne Punkte“ -- die Quelle nannte keine Tokenzahlen, oder die Bezugsquelle hat
    keinen Satz."""
    u = reply.get("usage") if isinstance(reply, dict) else None
    if not isinstance(u, dict):
        return None
    rate = parse_rate(rate_header)
    return {"in": tokens(u.get("prompt_tokens")), "out": tokens(u.get("completion_tokens")),
            "points": short(number(u.get("oaap_points"))),
            "factor": rate["factor"] if rate else None}


def sum_usage(items):
    """Summe mehrerer Modellzüge (eine Antwort mit Werkzeugschritten, ein Gespräch).

    {points, in, out, steps, without, factor} -- `points` ist None, wenn kein Zug Punkte
    hatte; `without` zählt die Züge ohne Punkte. Der Faktor ist der letzte genannte."""
    pts, tin, tout, steps, without, factor = 0.0, 0, 0, 0, 0, None
    for u in items:
        if not isinstance(u, dict):
            continue
        steps += 1
        if u.get("points") is None:
            without += 1
        else:
            pts += u["points"]
        tin += u.get("in") or 0
        tout += u.get("out") or 0
        if u.get("factor") is not None:
            factor = u["factor"]
    if not steps:
        return None
    return {"points": short(pts) if steps > without else None, "in": tin, "out": tout,
            "steps": steps, "without": without, "factor": factor}


def per_answer(msgs):
    """{Index der Antwort: Summe} -- eine Antwort zählt alle Modellzüge seit der letzten
    Frage (oder der letzten Antwort mit Text), also auch die Schritte mit Werkzeugen."""
    out, since = {}, []
    for i, m in enumerate(msgs):
        if not isinstance(m, dict):
            continue
        if m.get("role") == "user":
            since = []
        elif m.get("role") == "assistant" and m.get("by") != "chat":
            if isinstance(m.get("usage"), dict):
                since.append(m["usage"])
            if m.get("content") and not m.get("tool_calls"):
                s = sum_usage(since)
                if s:
                    out[i] = s
                since = []
    return out


def of_conversation(msgs):
    return sum_usage(m.get("usage") for m in msgs
                     if isinstance(m, dict) and m.get("role") == "assistant" and m.get("by") != "chat"
                     and isinstance(m.get("usage"), dict))


# ---------------------------------------------------------------- Modelle

def typical(pin, pout):
    if pin is None or pout is None:
        return None
    return short((TYPICAL_IN * pin + TYPICAL_OUT * pout) / 1000)


def model_entry(m):
    """Die Felder eines Eintrags aus /v1/models, die der Chat zeigt und vergleicht."""
    pin, pout = number(m.get("oaap_points_in")), number(m.get("oaap_points_out"))
    lin, lout = number(m.get("oaap_points_in_min")), number(m.get("oaap_points_out_min"))
    if pin is None or pout is None:
        pin = pout = lin = lout = None
    elif lin is None or lout is None:
        lin, lout = pin, pout
    ctx = m.get("oaap_context")
    return {"points_in": short(pin), "points_out": short(pout),
            "points_in_min": short(lin), "points_out_min": short(lout),
            "typical": typical(pin, pout), "typical_min": typical(lin, lout),
            "tools": m.get("oaap_tools") if isinstance(m.get("oaap_tools"), bool) else None,
            "context": ctx if isinstance(ctx, int) and not isinstance(ctx, bool) and ctx > 0 else None}


def saving_hint(models, current, needs_tools, conv_light):
    """Ein Modell, das deutlich weniger Punkte kostet und nichts aufgibt (§7, D10) -- oder None.

    Bedingungen, alle aus Daten: dieselbe oder eine strengere Ampel als das bisherige
    Modell (und höchstens die des Gesprächs); Werkzeuge, wenn der Assistent eine Sicht
    hat; mindestens so viel Kontext, wo das bisherige Modell ihn nennt; eine typische
    Antwort kostet höchstens die Hälfte -- verglichen wird das Höchste beider (wie die
    Ampel: was ein Aufruf höchstens kostet). Der Chat wechselt nie selbst."""
    cur = next((m for m in models if m.get("id") == current), None)
    if not cur or not cur.get("typical") or cur.get("light") not in LIGHT_RANK:
        return None
    best = None
    for m in models:
        if m.get("id") == current or m.get("typical") is None or m.get("light") not in LIGHT_RANK:
            continue
        if LIGHT_RANK[m["light"]] > LIGHT_RANK[cur["light"]]:
            continue
        if conv_light in LIGHT_RANK and LIGHT_RANK[m["light"]] > LIGHT_RANK[conv_light]:
            continue
        if needs_tools and m.get("tools") is not True:
            continue
        if cur.get("context") and (not m.get("context") or m["context"] < cur["context"]):
            continue
        if m["typical"] > cur["typical"] * SAVING_RATIO:
            continue
        if best is None or m["typical"] < best["typical"]:
            best = m
    if best is None:
        return None
    return {"model": best["id"], "typical": best["typical"], "from": current,
            "from_typical": cur["typical"], "light": best["light"]}


# ---------------------------------------------------------- Mein Verbrauch

def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (FileNotFoundError, ValueError):
        return {"v": 1, "days": {}, "titles": {}}
    if not isinstance(doc, dict) or not isinstance(doc.get("days"), dict):
        return {"v": 1, "days": {}, "titles": {}}
    doc.setdefault("titles", {})
    return doc


def record(folder, assistant_id, assistant_title, model, usage, when=None):
    """Einen Modellzug in den Verbrauch der Person schreiben: je Tag, Assistent und Modell
    [Punkte, Züge, Züge ohne Punkte, Token ein, Token aus]. Kein Inhalt, keine Frage."""
    if not isinstance(usage, dict):
        return
    day = (when or datetime.now()).strftime("%Y-%m-%d")
    key = f"{str(assistant_id)[:64]}\t{str(model)[:120]}"
    path = os.path.join(folder, LEDGER)
    with _LOCK:
        doc = _read(path)
        row = doc["days"].setdefault(day, {}).setdefault(key, [0, 0, 0, 0, 0])
        if usage.get("points") is None:
            row[2] += 1
        else:
            row[0] = short(row[0] + usage["points"])
        row[1] += 1
        row[3] += usage.get("in") or 0
        row[4] += usage.get("out") or 0
        if assistant_title:
            doc["titles"][str(assistant_id)[:64]] = str(assistant_title)[:120]
        for old in sorted(doc["days"])[:-KEEP_DAYS]:
            del doc["days"][old]
        os.makedirs(folder, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, path)


def _add(acc, key, row):
    a = acc.setdefault(key, [0, 0, 0, 0, 0])
    for i in range(5):
        a[i] = short(a[i] + row[i]) if i == 0 else a[i] + row[i]


def _rows(acc, label=None):
    return [dict({"key": k, "points": short(v[0]), "calls": v[1], "without": v[2],
                  "in": v[3], "out": v[4]}, **({"title": label(k)} if label else {}))
            for k, v in sorted(acc.items())]


def report(folder, today=None):
    """Der Verbrauch der Person: die letzten 31 Tage, die letzten 13 Monate, je Assistent
    und je Modell (dieser Monat und alles Gespeicherte)."""
    doc = _read(os.path.join(folder, LEDGER))
    today = today or datetime.now()
    month = today.strftime("%Y-%m")
    days, months, asst_m, asst_all, model_m, model_all, total = {}, {}, {}, {}, {}, {}, {}
    for day, cells in doc["days"].items():
        for key, row in cells.items():
            if not (isinstance(row, list) and len(row) == 5):
                continue
            aid, _, model = key.partition("\t")
            _add(days, day, row)
            _add(months, day[:7], row)
            _add(asst_all, aid, row)
            _add(model_all, model, row)
            _add(total, "all", row)
            if day.startswith(month):
                _add(asst_m, aid, row)
                _add(model_m, model, row)
    titles = doc.get("titles") or {}

    def title(aid):
        return titles.get(aid) or aid
    out_days = _rows(days)[-31:]
    by_asst = {r["key"]: dict(r, month=0) for r in _rows(asst_all, title)}
    for r in _rows(asst_m):
        by_asst[r["key"]]["month"] = r["points"]
    by_model = {r["key"]: dict(r, month=0) for r in _rows(model_all)}
    for r in _rows(model_m):
        by_model[r["key"]]["month"] = r["points"]
    return {"v": 1, "month": month, "days": out_days, "months": _rows(months)[-13:],
            "assistants": sorted(by_asst.values(), key=lambda r: -r["points"]),
            "models": sorted(by_model.values(), key=lambda r: -r["points"]),
            "total": (_rows(total) or [{"points": 0, "calls": 0, "without": 0, "in": 0, "out": 0}])[0]}
