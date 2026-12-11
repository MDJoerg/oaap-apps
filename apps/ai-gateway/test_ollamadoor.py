#!/usr/bin/env python3
"""Ollama-Tür (0.18.0): Pfad, 24-Stunden-Regel, Antworten.

Run: python3 apps/ai-gateway/test_ollamadoor.py
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dash  # noqa: E402
import ollamadoor as od  # noqa: E402

ok = fail = 0


def check(label, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  PASS  {label}")
    else:
        fail += 1
        print(f"  FAIL  {label} {detail}")


print("-- Pfad")
check("Schlüssel und Rest", od.split("/ollama/sk-oaap-abc/api/tags", "sk-oaap-") == ("sk-oaap-abc", "/api/tags"))
check("nur Schlüssel: „/“", od.split("/ollama/sk-oaap-abc", "sk-oaap-") == ("sk-oaap-abc", "/"))
check("kein Schlüssel (Messzugang): None", od.split("/ollama/geheim/api/tags", "sk-oaap-") is None)
check("anderer Präfix: None", od.split("/ollamax/sk-oaap-abc/", "sk-oaap-") is None)

print("\n-- 24 Stunden")
now = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)
fmt = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
check("ohne Ende: abgelehnt", "kein Ende" in od.refusal("", dash.parse, now))
check("Ende heute Abend: erlaubt", od.refusal(fmt(now + timedelta(hours=14)), dash.parse, now) == "")
check("Ende in 24 h 30 min: erlaubt (Spiel)", od.refusal(fmt(now + timedelta(hours=24, minutes=30)), dash.parse, now) == "")
check("Ende in 3 Tagen: abgelehnt", "länger als 24" in od.refusal(fmt(now + timedelta(days=3)), dash.parse, now))
check("kaputtes Datum: abgelehnt", od.refusal("morgen", dash.parse, now) != "")

print("\n-- Antworten")
check(":latest ab", od.bare("code:latest") == "code" and od.bare("code") == "code" and od.bare("a:7b") == "a:7b")
t = od.tags([("code", {}), ("chat", {})])
check("tags mit :latest", [m["name"] for m in t["models"]] == ["code:latest", "chat:latest"])
check("unbekannte Werkzeugfähigkeit zählt als ja", od.capabilities({}) == ["completion", "tools"])
check("ausdrücklich nein: ohne tools", od.capabilities({"tools": "false"}) == ["completion"])
check("Bilder nur bei ja", "vision" in od.capabilities({"vision": "true"}))
s = od.show("code", {"context": "131072"})
check("show: Kontext aus den Eigenschaften", s["model_info"]["oaap.context_length"] == 131072
      and s["model_info"]["general.architecture"] == "oaap")
check("show: ohne Kontext der Standard", od.show("x", {})["model_info"]["oaap.context_length"] == od.DEFAULT_CONTEXT)
check("Version mindestens 0.6.4", tuple(map(int, od.VERSION.split("."))) >= (0, 6, 4))

print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
