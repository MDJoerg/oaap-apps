"""Rückgängig und Wiederholen für den Entwurf (I-84, webbau 0.4.0).

Gespeichert wird der INHALT eines Stands (Seiten und Design), nie `rev` oder
`published`: Rückgängig ist eine neue Änderung am Entwurf, die einen alten Inhalt
zurückbringt -- die Fassungsnummer zählt weiter, und was veröffentlicht ist, bleibt
veröffentlicht, bis jemand wieder veröffentlicht.

Tippen in einem Feld wird zu einem Schritt zusammengefasst (gleicher Schlüssel
innerhalb von MERGE_SECONDS), sonst nähme Rückgängig Buchstaben einzeln zurück.
Die Stapel liegen auf Platte (/data/undo.json), damit ein Neustart der App sie
nicht vergisst. Gilt für alle, die den Entwurf ändern -- Editor und Chat.
Nur Standardbibliothek.
"""
import copy
import json
import os
import time

DEPTH = 50
MERGE_SECONDS = 20


def content(site):
    # seit 0.6.0 immer mit Sichtbarkeit, auch None (Seite von vorher) -- sonst nähme
    # Rückgängig die erste Einstellung an einer älteren Seite nicht zurück
    return {"pages": copy.deepcopy(site["pages"]), "design": copy.deepcopy(site["design"]),
            "visibility": copy.deepcopy(site.get("visibility"))}


def with_content(site, c):
    """Stände ohne den Schlüssel (Stapel und Fassungen von vor 0.6.0, Vorlagen) lassen
    die jetzige Sichtbarkeit stehen."""
    s = dict(site, pages=copy.deepcopy(c["pages"]), design=copy.deepcopy(c["design"]))
    if "visibility" in c:
        s["visibility"] = copy.deepcopy(c["visibility"])
    s["rev"] = int(site.get("rev") or 0) + 1
    return s


class History:
    def __init__(self, path):
        self.path = path
        self.undo, self.redo = [], []
        self.last_key, self.last_at = None, 0.0
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            self.undo, self.redo = list(d.get("undo") or []), list(d.get("redo") or [])
        except (OSError, ValueError):
            pass

    def _save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"undo": self.undo, "redo": self.redo}, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def record(self, before, after, key=None, label="", now=None):
        """Eine Änderung von `before` nach `after`. key: gleiche Stelle → ein Schritt."""
        now = now or time.time()
        if content(before) == content(after):
            return
        if key and key == self.last_key and now - self.last_at < MERGE_SECONDS and self.undo:
            self.last_at = now                    # derselbe Schritt, der alte Stand bleibt
            if not self.redo:
                return                            # nichts zu schreiben
        else:
            self.undo.append({"c": content(before), "label": label, "at": int(now)})
            del self.undo[:-DEPTH]
            self.last_key, self.last_at = key, now
        self.redo = []
        self._save()

    def step(self, site, back=True):
        """Rückgängig (back) oder Wiederholen: → neuer Entwurf oder None."""
        src, dst = (self.undo, self.redo) if back else (self.redo, self.undo)
        if not src:
            return None
        e = src.pop()
        dst.append({"c": content(site), "label": e.get("label") or "", "at": int(time.time())})
        del dst[:-DEPTH]
        self.last_key = None
        self._save()
        return with_content(site, e["c"])

    def counts(self):
        return {"undo": len(self.undo), "redo": len(self.redo),
                "undo_label": self.undo[-1]["label"] if self.undo else "",
                "redo_label": self.redo[-1]["label"] if self.redo else ""}
