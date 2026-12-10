"""Gleichzeitige Anfragen je Schlüssel (seit 0.16.0) — im Speicher, absichtlich.

Die Rate (Anfragen je Minute) bremst Menge, nicht Gleichzeitigkeit: Zwanzig
Teilnehmer einer Schulung, deren Werkzeug je drei Anfragen parallel stellt,
halten eine lokale Quelle auch unterhalb jeder Rate dauerhaft voll. Diese
Sperre zählt laufende Anfragen je Schlüssel. Wer über seiner Grenze ist,
wartet kurz auf einen freien Platz und bekommt erst danach ein 429 — ein
Werkzeug, das zwei Anfragen kurz hintereinander schickt, soll nicht scheitern,
nur weil die erste noch läuft.

Ein Neustart setzt die Zähler zurück; laufende Anfragen enden mit ihm ohnehin.
"""

import threading
import time


class ParallelGate:
    def __init__(self):
        self._cond = threading.Condition()
        self._running = {}

    def running(self, key_id):
        with self._cond:
            return self._running.get(key_id, 0)

    def acquire(self, key_id, limit, wait=0.0):
        """True, sobald ein Platz frei ist; False nach `wait` Sekunden ohne Platz.

        `limit` 0 heißt unbegrenzt — gezählt wird trotzdem, damit die Anzeige
        auch für Schlüssel ohne Grenze stimmt.
        """
        deadline = time.monotonic() + max(0.0, wait)
        with self._cond:
            while limit and self._running.get(key_id, 0) >= limit:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._cond.wait(left)
            self._running[key_id] = self._running.get(key_id, 0) + 1
            return True

    def release(self, key_id):
        with self._cond:
            n = self._running.get(key_id, 0) - 1
            if n > 0:
                self._running[key_id] = n
            else:
                self._running.pop(key_id, None)
            self._cond.notify_all()
