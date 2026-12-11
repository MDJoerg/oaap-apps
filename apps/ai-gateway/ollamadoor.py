"""Ollama-Tür (seit 0.18.0): Werkzeuge, die nur „Ollama“ können, an das Gateway.

Gemessen am 11.12.2026 mit GitHub Copilot 1.527.0 in Eclipse (Messzugang 0.17):
Copilot behält den Pfad der Ollama-Adresse und fragt
beim Einrichten `GET /api/version`, `GET /api/tags`, `POST /api/show`; der Chat
geht dann über `POST <adresse>/v1/chat/completions` — den OpenAI-Weg, mit
Strom und Werkzeugen. Eine Kopfzeile mit Schlüssel schickt es beim Einrichten
nicht.

Deshalb steht der Schlüssel im Pfad: `/ollama/<schlüssel>/…`. Ein Pfad landet
leichter in Logs und Verläufen als eine Kopfzeile (und an internen Knoten, deren
Zertifikat Eclipse nicht traut, geht nur http); darum gilt die Tür nur für
Schlüssel, deren Ende
höchstens 24 Stunden entfernt ist (Kohorte, täglich verlängert). Alles andere
— Modellnamen, Ampel, Budget, Rate, Parallel-Grenze, Messzeile — läuft wie
über `/v1`.
"""

from datetime import datetime, timedelta, timezone

PREFIX = "/ollama"
MAX_AHEAD = timedelta(hours=24)
# Wer morgens „bis heute“ verlängert, landet bei Tagesende Ortszeit; dazu
# Sommerzeit und Uhrabweichung — eine Stunde Spiel, nicht mehr.
SLACK = timedelta(hours=1)
VERSION = "0.9.0"          # Copilot verlangt mindestens 0.6.4
DEFAULT_CONTEXT = 32768
TAG = ":latest"


def split(path, key_prefix):
    """`/ollama/<schlüssel>/rest` → (schlüssel, "/rest") oder None, wenn kein Schlüssel."""
    rest = path[len(PREFIX):]
    if not rest.startswith("/"):
        return None
    seg, _, tail = rest[1:].partition("/")
    if not seg.startswith(key_prefix):
        return None
    return seg, "/" + tail


def refusal(expires_text, parse, now=None):
    """Leer, wenn der Schlüssel durch die Tür darf; sonst der Grund in Klartext."""
    if not expires_text:
        return ("Dieser Schlüssel hat kein Ende. Durch die Ollama-Tür gehen nur Schlüssel, "
                "die höchstens 24 Stunden gelten (Kohorte, täglich verlängern).")
    end = parse(expires_text)
    now = now or datetime.now(timezone.utc)
    if end is None or end - now > MAX_AHEAD + SLACK:
        return ("Dieser Schlüssel gilt länger als 24 Stunden. Die Ollama-Adresse geht über "
                "http, der Schlüssel ist dabei lesbar — deshalb nur mit kurzer Laufzeit. "
                "Der Betreiber verlängert die Kohorte jeweils bis heute.")
    return ""


def bare(name):
    """`code:latest` → `code`; Ollama-Werkzeuge hängen den Tag an."""
    return name[:-len(TAG)] if name.endswith(TAG) else name


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000000Z")


def _details():
    return {"parent_model": "", "format": "gguf", "family": "oaap", "families": ["oaap"],
            "parameter_size": "", "quantization_level": ""}


def tags(models):
    """`models`: [(name, props)] → Antwort von /api/tags."""
    return {"models": [{"name": n + TAG, "model": n + TAG, "modified_at": _now_iso(),
                        "size": 0, "digest": "0" * 64, "details": _details()}
                       for n, _p in models]}


def capabilities(props):
    """Werkzeuge nur weglassen, wenn das Modell sie ausdrücklich nicht kann:
    Copilot zeigt im Agent-Modus sonst kein Modell, und unbekannt ist nicht nein."""
    caps = ["completion"]
    if props.get("tools") != "false":
        caps.append("tools")
    if props.get("vision") == "true":
        caps.append("vision")
    return caps


def show(name, props):
    try:
        context = int(props.get("context") or 0) or DEFAULT_CONTEXT
    except ValueError:
        context = DEFAULT_CONTEXT
    return {"license": "", "modelfile": f"# Modellname {name} des OAAP-KI-Gateways\n",
            "parameters": "", "template": "", "details": _details(),
            "model_info": {"general.architecture": "oaap", "oaap.context_length": context,
                           "general.basename": name},
            "capabilities": capabilities(props), "modified_at": _now_iso()}
