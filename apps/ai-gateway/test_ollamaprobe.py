#!/usr/bin/env python3
"""Messzugang „Ollama-Attrappe“ (0.17.0): Geheimnis, Frist, Mitschrift ohne Inhalt.

Run: python3 apps/ai-gateway/test_ollamaprobe.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ollamaprobe  # noqa: E402

ok = fail = 0


def check(label, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  PASS  {label}")
    else:
        fail += 1
        print(f"  FAIL  {label} {detail}")


print("-- Geheimnis und Frist")
p = ollamaprobe.Probe()
check("aus: nichts passt", p.match("/ollama/x/api/tags") is None)
s = p.start(4, now=1000)
check("Geheimnis lang genug", len(s) >= 20, s)
check("richtiges Geheimnis: Pfad dahinter", p.match(f"/ollama/{s}/api/tags", now=1001) == "/api/tags")
check("nur das Geheimnis: „/“", p.match(f"/ollama/{s}", now=1001) == "/")
check("falsches Geheimnis: None", p.match("/ollama/falsch/api/tags", now=1001) is None)
check("Geheimnis als Präfix reicht nicht", p.match(f"/ollama/{s}x/api/tags", now=1001) is None)
check("anderer Präfix: None", p.match(f"/ollamax/{s}/api/tags", now=1001) is None)
check("nach Ablauf: None", p.match(f"/ollama/{s}/api/tags", now=1000 + 4 * 3600) is None)
s2 = p.start(2, now=2000)
check("verlängern behält das Geheimnis", s2 == s)
check("höchstens 24 Stunden", (p.start(99, now=3000) and p.until) == 3000 + 24 * 3600, p.until)
p.stop()
check("nach Beenden: None", p.match(f"/ollama/{s}/", now=3001) is None)
s3 = p.start(1, now=4000)
check("neuer Start: neues Geheimnis", s3 != s)

print("\n-- Mitschrift ohne Inhalt")
SATZ = "Geheimer-Prompt-Satz-0815"
raw = json.dumps({"model": "m1", "stream": True, "messages": [
    {"role": "system", "content": SATZ}, {"role": "user", "content": SATZ}],
    "tools": [{"type": "function", "function": {"name": "t", "description": SATZ}}],
    "options": {"temperature": 0.1}}).encode()
e = ollamaprobe.entry("POST", "/api/chat", ["a"], {"user-agent": "Eclipse/4.3",
                                                   "x-custom": SATZ}, raw, 200)
text = json.dumps(e)
check("kein Inhalt in der Mitschrift", SATZ not in text, text)
check("Form: Modell, Strom, Nachrichten, Werkzeuge",
      e["body"]["model"] == "m1" and e["body"]["stream"] is True and e["body"]["messages"] == 2
      and e["body"]["tools"] == 1 and e["body"]["roles"] == ["system", "user"], e["body"])
check("Feldnamen und Optionsnamen", e["body"]["keys"] == ["messages", "model", "options", "stream", "tools"]
      and e["body"]["options"] == ["temperature"], e["body"])
check("User-Agent gezeigt, fremde Kopfzeile nur als Name",
      e["shown"] == {"user-agent": "Eclipse/4.3"} and "x-custom" in e["headers"], e)
check("kein JSON: nur Größe", ollamaprobe.body_shape(b"hallo") == {"bytes": 5, "json": False})
for i in range(ollamaprobe.MAX_LOG + 5):
    p.note({"i": i})
check("Mitschrift begrenzt, neueste oben", len(p.entries()) == ollamaprobe.MAX_LOG
      and p.entries()[0]["i"] == ollamaprobe.MAX_LOG + 4)
p.clear()
check("leeren", p.entries() == [])

print("\n-- Antworten wie Ollama")
st, ct, b = ollamaprobe.respond("GET", "/", b"")
check("GET / → Ollama is running", st == 200 and b == b"Ollama is running")
st, ct, b = ollamaprobe.respond("GET", "/api/tags", b"")
check("/api/tags nennt das Messmodell", json.loads(b)["models"][0]["name"] == ollamaprobe.MODEL)
st, ct, b = ollamaprobe.respond("POST", "/api/show", b'{"model":"x"}')
check("/api/show mit Fähigkeiten und Kontextlänge", "tools" in json.loads(b)["capabilities"]
      and json.loads(b)["model_info"]["llama.context_length"] > 0)
st, ct, parts = ollamaprobe.respond("POST", "/api/chat", b'{"model":"x","messages":[]}')
lines = [json.loads(x) for x in parts]
check("/api/chat strömt NDJSON (Standard stream=true)", ct == "application/x-ndjson"
      and lines[-1]["done"] and not lines[0]["done"], lines[:1])
check("zusammengesetzt ergibt sich der feste Satz",
      "".join(x["message"]["content"] for x in lines) == ollamaprobe.REPLY)
st, ct, b = ollamaprobe.respond("POST", "/api/chat", b'{"model":"x","stream":false}')
check("/api/chat ohne Strom: ein Objekt", json.loads(b)["done"] is True)
st, ct, b = ollamaprobe.respond("POST", "/api/generate", b'{"stream":false}')
check("/api/generate mit response", json.loads(b)["response"] == ollamaprobe.REPLY)
st, ct, parts = ollamaprobe.respond("POST", "/v1/chat/completions", b'{"stream":true}')
check("OpenAI-Weg strömt SSE mit [DONE]", ct == "text/event-stream" and parts[-1] == b"data: [DONE]\n\n")
st, ct, b = ollamaprobe.respond("GET", "/api/irgendwas", b"")
check("Unbekanntes: 404 mit Hinweis", st == 404 and "Mitschrift" in json.loads(b)["error"])

print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
