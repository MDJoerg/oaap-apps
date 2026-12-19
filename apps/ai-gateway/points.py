"""KI-Punkte — was eine Nutzung wiegt (RFC-0155 Stufe 1, Spec 0.11 §5.2).

Die Ampel sagt, **was mit den Daten geschehen darf**. Punkte sagen, **was
eine Nutzung wiegt**. Beides sind Erklärungen des Betreibers, und beides
bleibt getrennt: Ein leichtes Modell ist nicht erlaubter, weil es wenig
Punkte kostet. Nichts hier liest oder ändert eine Farbe.

- **Der Satz** steht an der **Bezugsquelle**, nicht am Modellnamen: Ein
  Modellname kann zwischen Zielen verschiedenen Gewichts ausweichen, und
  ein Aufruf trägt das Gewicht des Ziels, das wirklich geantwortet hat.
  Zwei Zahlen: Punkte je 1.000 Token Eingabe und je 1.000 Token Ausgabe.
  Kein Satz heißt „ohne Punkte“, nicht null; 0 ist erlaubt und heißt
  „kostet nichts“ — auch das ist eine Auskunft.
- **Keine Währung.** Punkte sind kein Geld und werden nirgends in OAAP zu
  Geld (RFC-0155 D1). Ein Bericht außerhalb darf übersetzen.
- **Ohne Token-Zahlen keine Punkte**, nie geschätzt (D4).
- **Der Schnappschuss:** Satz und Faktor stehen mit in der Messzeile. Ein
  geänderter Satz schreibt keinen vergangenen Aufruf um (RFC-0064).
- **Ein Aufrufer setzt keine Punkte.** Was in der Anfrage steht, wird nie
  gelesen; Punkte kommen nur aus dem eigenen Satz.

Der Lastfaktor (Stufe 4) ist hier schon Teil der Rechnung, steht aber bis
dahin immer auf 1.
"""
import json
import re

# Ein Satz ist eine Dezimalzahl ≥ 0 mit höchstens vier Nachkommastellen.
# Die Obergrenze ist kein Preisdeckel, sondern ein Tippfehlerfang: 1.000.000
# Punkte je 1.000 Token hat niemand gemeint.
RATE_MAX = 1_000_000
_RATE = re.compile(r"^\d{1,7}([.,]\d{1,4})?$")

# Die Grenzen des Faktors (D5) — gilt ab Stufe 4, bis dahin ist er 1.
FACTOR_MIN, FACTOR_MAX = 0.5, 2.0

# Was „eine typische Antwort“ ist, wenn der Chat eine Zahl statt zweier zeigt (D2).
TYPICAL_IN, TYPICAL_OUT = 500, 500


def parse_rate(text, name="Satz"):
    """Text aus dem Formular → Zahl oder None (leer = kein Satz). Wirft ValueError."""
    if text is None:
        return None
    if isinstance(text, bool):
        raise ValueError(f"{name}: eine Zahl ab 0, keine Ja/Nein-Angabe.")
    if isinstance(text, (int, float)):
        value = float(text)
    else:
        raw = str(text).strip()
        if raw == "":
            return None
        if not _RATE.match(raw):
            raise ValueError(f"{name}: „{raw}“ ist keine Zahl ab 0 (höchstens vier "
                             "Nachkommastellen, z. B. 0,5 oder 12).")
        value = float(raw.replace(",", "."))
    if value != value or value < 0 or value > RATE_MAX:      # NaN, negativ, Tippfehler
        raise ValueError(f"{name}: zwischen 0 und {RATE_MAX:,} Punkte je 1.000 Token."
                         .replace(",", "."))
    return round(value, 4)


def rate_of(src):
    """(ein, aus) einer Bezugsquelle oder None, wenn kein Satz gesetzt ist.

    Ein halber Satz (nur ein oder nur aus) gilt als keiner: Eine Rechnung
    mit einer erfundenen zweiten Zahl wäre eine Schätzung.
    """
    if not src:
        return None
    rin, rout = src.get("points_in"), src.get("points_out")
    if rin is None or rout is None:
        return None
    return float(rin), float(rout)


def factor_now(src):
    """Der Lastfaktor beim Start eines Aufrufs. Stufe 1: immer 1."""
    return 1.0


def compute(in_tokens, out_tokens, rate, factor=1.0):
    """Punkte eines Aufrufs, auf zwei Stellen — oder None.

    None, wenn kein Satz da ist oder die Quelle **keine** Token-Zahl nannte.
    Nennt sie nur eine (Embeddings haben keine Ausgabe), zählt die andere
    als 0: das ist dann wahr, nicht geschätzt.
    """
    if rate is None or (in_tokens is None and out_tokens is None):
        return None
    rin, rout = rate
    value = ((in_tokens or 0) / 1000.0 * rin + (out_tokens or 0) / 1000.0 * rout) * factor
    return round(value, 2)


def typical(rate, factor=1.0):
    """Punkte einer typischen Antwort (500 Token ein, 500 aus)."""
    return compute(TYPICAL_IN, TYPICAL_OUT, rate, factor)


def num(value):
    """Eine Zahl so kurz wie ehrlich: 2.0 → 2, 1.25 → 1.25."""
    if value is None:
        return None
    value = round(float(value), 4)
    return int(value) if value.is_integer() else value


def rate_header(rate, factor):
    """`X-OAAP-Points-Rate: in=1.5, out=6, factor=1` — beim Start bekannt."""
    return f"in={num(rate[0])}, out={num(rate[1])}, factor={num(factor)}"


def alias_range(alias, suppliers, candidates):
    """Spanne eines Modellnamens für diesen Schlüssel: schwerstes und leichtestes Ziel.

    `candidates` sind die für diesen Schlüssel erreichbaren Ziele
    (supply.candidates). Fehlt einem davon der Satz, ist das Höchste
    unbekannt — dann gibt es keine Spanne statt einer zu niedrigen (dieselbe
    Lesart wie die Ampel: was ein Aufruf **höchstens** kostet).
    """
    rates = []
    for row in candidates:
        rate = rate_of(row["supplier"])
        if rate is None:
            return {}
        rates.append(rate)
    if not rates:
        return {}
    return {"oaap_points_in": num(max(r[0] for r in rates)),
            "oaap_points_out": num(max(r[1] for r in rates)),
            "oaap_points_in_min": num(min(r[0] for r in rates)),
            "oaap_points_out_min": num(min(r[1] for r in rates))}


def annotate(doc, points):
    """`usage.oaap_points` in ein Antwort-Dokument setzen — nur, wenn es `usage` hat.

    Was die Quelle dort schon unter diesem Namen schrieb, wird ersetzt:
    Dieses Gateway nennt seine eigene Zahl (in der Kette übernimmt erst
    Stufe 3 die der aufgerufenen Stelle).
    """
    if not isinstance(doc, dict) or not isinstance(doc.get("usage"), dict):
        return None
    usage = dict(doc["usage"])
    usage.pop("oaap_points", None)
    if points is not None:
        usage["oaap_points"] = num(points)
    out = dict(doc)
    out["usage"] = usage
    return out


def annotate_body(raw, points):
    """Ein nicht gestreamter Rumpf mit `usage.oaap_points`; unverändert, wenn das nicht geht."""
    try:
        doc = json.loads(raw)
    except Exception:
        return raw
    out = annotate(doc, points)
    if out is None:
        return raw
    return json.dumps(out, ensure_ascii=False).encode("utf-8")
