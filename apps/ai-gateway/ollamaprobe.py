"""Messzugang „Ollama-Attrappe“ (seit 0.17.0) — nur zum Messen, kein Modell.

Frage dahinter: Welche Pfade ruft ein Werkzeug (GitHub Copilot in Eclipse,
VS Code …) auf, wenn man ihm eine Ollama-Adresse gibt — und schickt es die
Adresse mit Pfad oder schneidet es ihn ab? Erst wenn das gemessen ist, lohnt
eine echte Ollama-Tür (Schlüssel im Pfad, Übersetzung auf /v1).

- Erreichbar unter `/ollama/<geheimnis>/…` (Route `public`), nur solange der
  Betreiber die Messung gestartet hat, höchstens 24 Stunden je Start.
- Ohne laufende Messung oder mit falschem Geheimnis: 404, ohne Unterschied.
- Mitgeschrieben wird, was die Form der Anfrage zeigt, **nie ein Inhalt**:
  Methode, Pfad hinter dem Geheimnis, Namen der Query-Parameter, Namen der
  Kopfzeilen, User-Agent, Rumpfgröße, die Schlüssel des JSON-Rumpfs, dazu
  `model`, `stream`, Zahl der Nachrichten und Werkzeuge. Keine Texte.
- Alles nur im Speicher; ein Neustart beendet Messung und Mitschrift.
- Geantwortet wird so, wie Ollama antwortet — mit einem festen Satz statt
  eines Modells, damit das Werkzeug weiterfragt und wir den ganzen Ablauf sehen.
"""

import collections
import hmac
import json
import secrets
import threading
import time

PREFIX = "/ollama"
MAX_HOURS = 24
MAX_LOG = 300
MODEL = "oaap-messung:latest"
REPLY = ("Messzugang des OAAP-KI-Gateways: Ihre Anfrage ist angekommen. "
         "Hier antwortet kein Modell.")
# Diese Kopfzeilen sagen etwas über das Werkzeug, nicht über Inhalte; ihr
# Wert wird gezeigt. Von allen anderen nur der Name.
SHOWN_HEADERS = ("user-agent", "content-type", "accept", "x-stainless-lang",
                 "x-stainless-package-version", "editor-version", "editor-plugin-version",
                 "copilot-integration-id", "openai-intent")


class Probe:
    def __init__(self):
        self._lock = threading.Lock()
        self.secret = ""
        self.until = 0.0          # Unix-Zeit
        self.log = collections.deque(maxlen=MAX_LOG)

    def start(self, hours, now=None):
        """Startet (oder verlängert) die Messung; ein neues Geheimnis nur beim Start."""
        hours = max(1, min(MAX_HOURS, int(hours or 1)))
        now = time.time() if now is None else now
        with self._lock:
            if not self.active(now):
                self.secret = secrets.token_urlsafe(18)
            self.until = now + hours * 3600
            return self.secret

    def stop(self):
        with self._lock:
            self.secret, self.until = "", 0.0

    def clear(self):
        with self._lock:
            self.log.clear()

    def active(self, now=None):
        now = time.time() if now is None else now
        return bool(self.secret) and now < self.until

    def match(self, path, now=None):
        """Pfad hinter dem Geheimnis (mindestens „/“) oder None."""
        if not self.active(now):
            return None
        rest = path[len(PREFIX):]
        if not rest.startswith("/"):
            return None
        given, _, tail = rest[1:].partition("/")
        if not given or not hmac.compare_digest(given.encode(), self.secret.encode()):
            return None
        return "/" + tail

    def note(self, entry):
        with self._lock:
            self.log.appendleft(entry)

    def entries(self):
        with self._lock:
            return list(self.log)


def body_shape(raw):
    """Form des Rumpfs ohne Inhalt."""
    shape = {"bytes": len(raw or b"")}
    if not raw:
        return shape
    try:
        doc = json.loads(raw)
    except Exception:
        shape["json"] = False
        return shape
    if not isinstance(doc, dict):
        shape["json"] = type(doc).__name__
        return shape
    shape["keys"] = sorted(doc)
    if isinstance(doc.get("model"), str):
        shape["model"] = doc["model"][:80]
    if "stream" in doc:
        shape["stream"] = doc["stream"]
    if isinstance(doc.get("messages"), list):
        shape["messages"] = len(doc["messages"])
        shape["roles"] = sorted({str(m.get("role")) for m in doc["messages"] if isinstance(m, dict)})
    if isinstance(doc.get("tools"), list):
        shape["tools"] = len(doc["tools"])
    if isinstance(doc.get("options"), dict):
        shape["options"] = sorted(doc["options"])
    return shape


def entry(method, rest, query_names, headers, raw, status):
    shown = {k: headers[k][:200] for k in SHOWN_HEADERS if k in headers}
    return {"time": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "method": method,
            "path": rest, "query": sorted(query_names), "status": status,
            "headers": sorted(headers), "shown": shown, "body": body_shape(raw)}


def _now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S.000000000Z", time.gmtime())


DETAILS = {"parent_model": "", "format": "gguf", "family": "llama", "families": ["llama"],
           "parameter_size": "8B", "quantization_level": "Q4_K_M"}


def respond(method, rest, raw):
    """(status, content_type, body) — body ist bytes oder eine Liste von Teilen (Strom)."""
    try:
        doc = json.loads(raw) if raw else {}
        if not isinstance(doc, dict):
            doc = {}
    except Exception:
        doc = {}
    path = rest.rstrip("/") or "/"
    j = lambda d, s=200: (s, "application/json; charset=utf-8", json.dumps(d).encode())  # noqa: E731

    if path == "/" and method in ("GET", "HEAD"):
        return 200, "text/plain; charset=utf-8", b"Ollama is running"
    if path == "/api/version":
        return j({"version": "0.9.0"})
    if path == "/api/tags":
        return j({"models": [{"name": MODEL, "model": MODEL, "modified_at": _now_iso(),
                              "size": 4920753328, "digest": "0" * 64, "details": DETAILS}]})
    if path == "/api/ps":
        return j({"models": []})
    if path == "/api/show" and method == "POST":
        return j({"license": "", "modelfile": f"FROM {MODEL}\n", "parameters": "",
                  "template": "{{ .Prompt }}", "details": DETAILS,
                  "model_info": {"general.architecture": "llama",
                                 "general.parameter_count": 8030261248,
                                 "llama.context_length": 131072,
                                 "llama.embedding_length": 4096},
                  "capabilities": ["completion", "tools"], "modified_at": _now_iso()})
    if path in ("/api/chat", "/api/generate") and method == "POST":
        chat = path == "/api/chat"
        model = doc.get("model") or MODEL

        def part(text, done):
            d = {"model": model, "created_at": _now_iso(), "done": done}
            if chat:
                d["message"] = {"role": "assistant", "content": text}
            else:
                d["response"] = text
            if done:
                d.update(done_reason="stop", total_duration=1000000, load_duration=0,
                         prompt_eval_count=1, eval_count=len(REPLY.split()), eval_duration=1000000)
            return d
        if doc.get("stream", True) is False:
            return j(part(REPLY, True))
        words = REPLY.split(" ")
        lines = [json.dumps(part(w + ("" if i == len(words) - 1 else " "), False)).encode() + b"\n"
                 for i, w in enumerate(words)]
        lines.append(json.dumps(part("", True)).encode() + b"\n")
        return 200, "application/x-ndjson", lines
    if path == "/v1/models":
        return j({"object": "list", "data": [{"id": MODEL, "object": "model", "created": 0,
                                               "owned_by": "oaap"}]})
    if path == "/v1/chat/completions" and method == "POST":
        model = doc.get("model") or MODEL
        if not doc.get("stream"):
            return j({"id": "messung", "object": "chat.completion", "created": int(time.time()),
                      "model": model,
                      "choices": [{"index": 0, "finish_reason": "stop",
                                   "message": {"role": "assistant", "content": REPLY}}],
                      "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        base = {"id": "messung", "object": "chat.completion.chunk",
                "created": int(time.time()), "model": model}
        lines = [b"data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {
                    "role": "assistant", "content": REPLY}, "finish_reason": None}]}).encode() + b"\n\n",
                 b"data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {},
                                                               "finish_reason": "stop"}]}).encode() + b"\n\n",
                 b"data: [DONE]\n\n"]
        return 200, "text/event-stream", lines
    return j({"error": f"Messzugang: {method} {path} kennt die Attrappe nicht "
                       "(steht trotzdem in der Mitschrift)."}, 404)
