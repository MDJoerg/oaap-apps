"""Die Ablage der Vorgaenge (RFC-0061 §1, Q4): SQLite im eigenen Volume.

Nur Standardbibliothek. Alles, was eine Regel ist, steht HIER und nicht
im HTTP-Teil -- damit der Test die Regeln pruefen kann, ohne einen
Server zu starten:

- Eintraege sind nur anhaengbar. Ein Kommentar wird nicht geaendert,
  ein Vorgang nicht geloescht.
- Ein Statuswechsel folgt der Tabelle NEXT (RFC-0061 §4, ohne `voting`).
  `rejected` braucht eine Begruendung. `handed_over` setzt nur eine
  freigegebene Uebergabe, nie das Statusformular.
- Ein Verschieben macht den alten Bereich zum Beobachter.
- Die beglaubigten Angaben (`tech.attested`) kommen aus den Kopfzeilen
  des Gateways; was der Browser schickt, steht getrennt daneben
  (`tech.browser`) und kann die beglaubigten nie ueberschreiben.
"""
import calendar
import hashlib
import json
import random
import re
import sqlite3
import threading
import time
import uuid
from urllib.parse import unquote

import einheiten
import prozess

KINDS = ("bug", "question", "idea", "change", "internal")
# was der Knopf anbietet; `internal` legt man in der App an (§6)
BUTTON_KINDS = ("bug", "question", "idea", "change")

KIND_LABEL = {"bug": "Fehler", "question": "Frage", "idea": "Idee",
              "change": "Änderungswunsch", "internal": "Intern"}
STATUS_LABEL = {"new": "neu", "triage": "Klärung", "in_progress": "in Arbeit",
                "answered": "beantwortet", "closed": "geschlossen",
                "rejected": "abgelehnt", "reopened": "wieder offen",
                "handed_over": "übergeben",
                # 0.10.0 (RFC-0103 D4): feste Unterstatus von „in Arbeit“
                "clarify_internal": "in Klärung intern", "clarify_external": "in Klärung extern",
                "waiting_test": "wartet auf Test", "waiting_reporter": "Rückfrage an die Meldende",
                # 0.14.0 (RFC-0105 D6): ein Spezialist wartet auf die Freigabe eines Menschen
                "waiting_approval": "wartet auf Freigabe",
                # 0.15.0 (RFC-0105 D6/D7): eine Rückfrage an einen Spezialisten oder Menschen ist offen
                "waiting_consult": "wartet auf Rückmeldung",
                # 0.22.0 (RFC-0134 §5): der Leiter wartet auf das Ergebnis eines Auftrags
                "waiting_task": "wartet auf Auftrag"}
# 0.10.0: dieselben Übergänge wie `in_progress`. Fest, nicht je Mandant: Auswertungen,
# die MCP-Tür und der Chat brauchen Wörter, die sie kennen.
SUBSTATUS = ("clarify_internal", "clarify_external", "waiting_test", "waiting_reporter", "waiting_approval",
             "waiting_consult", "waiting_task")

# RFC-0061 §4. `voting` (§7) kommt mit seiner Stufe. `handed_over` (§5)
# steht hier, damit die Regel EINE Tabelle bleibt; erreicht wird es nur
# ueber release() -- das Statusformular laesst es aus (MANUAL).
NEXT = {
    "new":         ("triage", "in_progress", "answered", "rejected", "handed_over"),
    "triage":      ("in_progress", "answered", "rejected", "handed_over"),
    "in_progress": ("triage", "answered", "rejected", "handed_over"),
    "answered":    ("in_progress", "closed"),
    "closed":      ("reopened",),
    "rejected":    ("reopened",),
    "reopened":    ("triage", "in_progress", "answered", "rejected", "handed_over"),
    "handed_over": ("in_progress", "answered", "rejected"),
}
# 0.14.0: „wartet auf Freigabe“ setzt nur ein Plan des Spezialisten, nie das Statusformular
# 0.15.0: „wartet auf Rückmeldung“ setzt nur eine Rückfrage
# 0.22.0: „wartet auf Auftrag“ setzt nur ein Auftrag des Leiters
MANUAL_EXCLUDED = ("handed_over", "waiting_approval", "waiting_consult", "waiting_task")

# 0.15.0 (RFC-0105 §5): Rückfragen an Spezialisten je Vorgang; Antworten von Spezialisten auf
# Spezialisten in Folge, danach ist ein Mensch dran
CONSULT_SPECIALISTS_MAX = 3
SPEC_TO_SPEC_IN_ROW = 2
# 0.22.0 (RFC-0134 §5, D4): Aufträge des Leiters je Vorgang (Mandant nur niedriger), einer zur Zeit
TASKS_MAX = 8
# 0.23.0 (RFC-0134 §8, D8): warum ein Vorgang zur Prüfung steht, und was die Prüfung ergab.
# Mehrere Gründe sammeln sich (Komma), eine Prüfung löscht sie alle.
REVIEW_REASON = {"lead": "vom Leiter", "person": "von Hand", "no_write": "geschlossen ohne Änderung",
                 "limit": "Grenze erreicht", "lifted": "Änderung ohne Einzelfreigabe", "sample": "Stichprobe"}
REVIEW_RESULT = {"ok": "in Ordnung", "rework": "Nacharbeit"}
# D8 (b): Anteil der vom Leiter geschlossenen Vorgänge, die als Stichprobe zur Prüfung gehen (je Bereich)
REVIEW_SHARE = 10


def _with_substatus(nxt):
    """0.10.0 (RFC-0103 D4): überall, wo `in_progress` erreichbar ist, auch die
    Unterstatus; aus einem Unterstatus dieselben Wege wie aus `in_progress`, dazu
    zurück nach `in_progress` und in die anderen Unterstatus."""
    out = {}
    for k, v in nxt.items():
        v = list(v)
        if "in_progress" in v:
            i = v.index("in_progress") + 1
            v[i:i] = list(SUBSTATUS)
        elif k == "in_progress":
            v = list(SUBSTATUS) + v
        out[k] = tuple(v)
    for sub in SUBSTATUS:
        out[sub] = tuple(["in_progress"] + [x for x in SUBSTATUS if x != sub]
                         + list(nxt["in_progress"]))
    return out


NEXT = _with_substatus(NEXT)
# 0.9.0 (RFC-0103 D10/D11): wie ein Vorgang geschlossen wurde -- eine Markierung am
# Schließen, kein eigener Status. Leer: von den Bearbeitenden geschlossen.
MARK_LABEL = {"accepted": "Lösung passt", "no_response": "ohne Rückmeldung",
              # 0.23.0 (RFC-0134 §7, D7): der Leiter schloss einen Vorgang eines anderen Systems mit Beleg
              "closed_by_lead": "durch die Leitung",
              # 0.31.0 (RFC-0152 Stufe 5, §7): ein Kind-Vorgang gab sein Ergebnis an den Eltern-Vorgang
              "returned": "an den übergeordneten Vorgang zurückgegeben"}
# 0.31.0 (Stufe 5): Kind-Vorgänge höchstens so tief geschachtelt; ein Service-Aufruf
# wartet so lange, und nach einem Fehler kommt der nächste Versuch nach diesen Sekunden
CALL_DEPTH_MAX = 5
SERVICE_TIMEOUT = 20
SERVICE_RETRY = (60, 300, 1800)
SERVICE_ANSWER_MAX = 64 * 1024
ACCEPT_DAYS = 14
OPEN = ("new", "triage", "in_progress", "answered", "reopened", "handed_over") + SUBSTATUS

# RFC-0061 §5.2 / §10.3: was eine Uebergabe NIE enthalten darf. Geprueft
# wird das fertige Dokument, Schluessel fuer Schluessel und in jeder Tiefe
# -- nicht die Funktion, die es baut. Eine neue Zeile dort, die eine
# Person mitnaehme, faellt hier auf statt beim Empfaenger.
FORBIDDEN_KEYS = frozenset({"reporter", "reporter_name", "user_id", "user",
                            "on_behalf_of", "observers", "actor", "actor_name",
                            "roles", "email", "display_name"})
PARTNER_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
HANDOVER_BROWSER = ("path", "user_agent", "screen", "language", "last_error",
                    "last_failed_fetch")
ENDED = ("closed", "rejected")

# Q6: wer die meldende Person war, nachdem die Frist abgelaufen ist
REMOVED = "removed"
REMOVED_NAME = "entfernt"
RETENTION_MONTHS = 12

DEFAULT_QUEUE = "eingang"
QUEUE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")

# Was der Browser mitschicken darf, und wie lang (RFC-0061 §3.1). Alles
# andere wird verworfen, nicht gespeichert.
BROWSER_FIELDS = {"path": 300, "user_agent": 300, "screen": 60,
                  "language": 40, "last_error": 400, "last_failed_fetch": 400}

TITLE_MAX = 200
BODY_MAX = 10000
# 0.6.0 (RFC-0101 Stufe 3): Unterart und Felder, die die Seite einer App mitgibt
# (`chat-answer` vom Chat). Keine Vorlagen nach RFC-0061 §6 -- nur eine geprüfte
# Form: Kennung, flache Schlüssel, JSON-Werte, eine Obergrenze. Getrennt von dem,
# was das Gateway beglaubigt, und so angezeigt.
SUBKIND = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
FIELD_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
FIELDS_MAX = 40000
FIELDS_KEYS = 60


class Refused(Exception):
    """Eine Regel sagt nein; der Text geht so an den Menschen."""


def check_outgoing(doc, path="doc"):
    """Wirft, wenn ein Dokument, das den Mandanten verlaesst, irgendwo
    einen verbotenen Schluessel traegt (RFC-0061 §10.3)."""
    if isinstance(doc, dict):
        for k, v in doc.items():
            if k in FORBIDDEN_KEYS:
                raise Refused(f"Eine Übergabe darf '{k}' nicht enthalten ({path}.{k}).")
            check_outgoing(v, f"{path}.{k}")
    elif isinstance(doc, list):
        for i, v in enumerate(doc):
            check_outgoing(v, f"{path}[{i}]")


def canonical(doc):
    """Die Bytes, die gehen: sortiert, ohne Leerraum. Vorschau, Hash und
    Versand lesen dieselbe Fassung."""
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _iso(t):
    """Ein Zeitpunkt (Sekunden) in der Form von _now -- Fristen vergleichen sich als Text."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def _epoch(iso):
    try:
        return calendar.timegm(time.strptime((iso or "")[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return 0


def _months_before(ts, months):
    """Derselbe Zeitpunkt `months` Kalendermonate frueher, als ISO-Zeit.
    Ein Tag, den es im Zielmonat nicht gibt (31.), wird der letzte."""
    t = time.gmtime(ts)
    y, mo = divmod(t.tm_year * 12 + (t.tm_mon - 1) - months, 12)
    mo += 1
    last = [31, 29 if (y % 4 == 0 and y % 100 != 0) or y % 400 == 0 else 28,
            31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mo - 1]
    return (f"{y:04d}-{mo:02d}-{min(t.tm_mday, last):02d}T"
            f"{t.tm_hour:02d}:{t.tm_min:02d}:{t.tm_sec:02d}Z")


def _clip(v, n):
    v = "" if v is None else str(v)
    return v[:n]


def _plain(v, depth=0):
    """Nur JSON-Werte, höchstens vier Ebenen tief."""
    if depth > 4:
        return False
    if v is None or isinstance(v, (str, bool, int, float)):
        return True
    if isinstance(v, list):
        return all(_plain(x, depth + 1) for x in v)
    if isinstance(v, dict):
        return all(isinstance(k, str) and _plain(x, depth + 1) for k, x in v.items())
    return False


def check_fields(subkind, fields):
    """(Unterart, Felder) geprüft -- oder Refused mit einem Satz."""
    if subkind in (None, ""):
        if fields:
            raise Refused("Felder gibt es nur mit einer Unterart (subkind).")
        return "", {}
    if not isinstance(subkind, str) or not SUBKIND.match(subkind):
        raise Refused("subkind: Kleinbuchstaben, Ziffern, Bindestrich, höchstens 40 Zeichen.")
    fields = {} if fields is None else fields
    if not isinstance(fields, dict) or len(fields) > FIELDS_KEYS:
        raise Refused(f"fields: ein Objekt mit höchstens {FIELDS_KEYS} Schlüsseln.")
    for k, v in fields.items():
        if not FIELD_KEY.match(k):
            raise Refused(f"fields: {k[:40]!r} ist kein Feldname (a-z, 0-9, _).")
        if not _plain(v):
            raise Refused(f"fields.{k}: nur Text, Zahlen, Listen und Objekte, höchstens vier Ebenen.")
    if len(json.dumps(fields, ensure_ascii=False).encode("utf-8")) > FIELDS_MAX:
        raise Refused(f"fields: zusammen höchstens {FIELDS_MAX} Bytes.")
    return subkind, fields


def _service_call(url, doc, timeout=SERVICE_TIMEOUT):
    """0.31.0 (§6.5): POST JSON an die Destination; die Antwort ist ein JSON-Objekt.
    -> (True, Objekt) oder (False, Fehler in einem Satz). Den Schlüssel ergänzt die Plattform."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, data=json.dumps(doc, ensure_ascii=False).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(SERVICE_ANSWER_MAX + 1)
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except Exception as e:          # Netz, Zeit, TLS: ein Satz, kein Stapel
        return False, f"nicht erreichbar ({type(e).__name__})"
    if len(raw) > SERVICE_ANSWER_MAX:
        return False, f"Antwort größer als {SERVICE_ANSWER_MAX // 1024} KB"
    try:
        ans = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError):
        return False, "Antwort ist kein JSON"
    if not isinstance(ans, dict):
        return False, "Antwort ist kein JSON-Objekt"
    return True, ans


class Store:
    def __init__(self, path, events=False):
        # 0.20.0 (RFC-0127 Stufe 1.5): nur mit OAAP_EVENTS_KEY füllt sich der
        # Ereignis-Ausgang -- ohne Schlüssel gibt es auf diesem Knoten keine Ereignisse
        self.events = bool(events)
        # 0.28.0 (RFC-0152 Stufe 2): die Einheiten (einheiten.Source) -- None = Rollen
        # lösen sich wie in Stufe 1 in den Bereich auf
        self.org = None
        # 0.31.0 (Stufe 5, §6.5): Name einer Destination -> ihre Adresse (die App liest
        # OAAP_DESTINATION_<NAME>_URL); und wie ein Service gerufen wird (Tests ersetzen es)
        self.destination_url = lambda name: None
        self.service_call = _service_call
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock, self.db:
            self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS queues (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS cases (
                id TEXT PRIMARY KEY, number TEXT UNIQUE NOT NULL,
                kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
                status TEXT NOT NULL, queue TEXT NOT NULL,
                reporter TEXT NOT NULL, reporter_name TEXT NOT NULL,
                object_kind TEXT NOT NULL DEFAULT '', object_id TEXT NOT NULL DEFAULT '',
                source_instance TEXT NOT NULL DEFAULT '',
                source_app TEXT NOT NULL DEFAULT '',
                tech TEXT NOT NULL DEFAULT '{}',
                created TEXT NOT NULL, updated TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS entries (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL,
                at TEXT NOT NULL, actor TEXT NOT NULL, actor_name TEXT NOT NULL,
                type TEXT NOT NULL, text TEXT NOT NULL DEFAULT '',
                data TEXT NOT NULL DEFAULT '{}');
            CREATE TABLE IF NOT EXISTS observers (
                case_id TEXT NOT NULL, queue TEXT NOT NULL,
                PRIMARY KEY (case_id, queue));
            CREATE TABLE IF NOT EXISTS counters (year TEXT PRIMARY KEY, n INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS cases_queue ON cases(queue, status);
            CREATE INDEX IF NOT EXISTS cases_reporter ON cases(reporter);
            CREATE INDEX IF NOT EXISTS entries_case ON entries(case_id, seq);
            """)
            # RFC-0061 §2.2: jeder Mandant hat einen Eingang, ab Installation
            self.db.execute("INSERT OR IGNORE INTO queues (id, title, created) VALUES (?,?,?)",
                            (DEFAULT_QUEUE, "Eingang", _now()))
            # 0.1.1 (Q6): wann ein Vorgang endete, und wann seine
            # Personendaten entfernt wurden. Eine Ablage aus 0.1.0 bekommt
            # die Spalten hier; `ended` leitet sich aus dem letzten
            # Statuseintrag ab, damit die Frist auch fuer sie laeuft.
            have = {r[1] for r in self.db.execute("PRAGMA table_info(cases)")}
            if "ended" not in have:
                self.db.execute("ALTER TABLE cases ADD COLUMN ended TEXT NOT NULL DEFAULT ''")
                self.db.execute(
                    "UPDATE cases SET ended = COALESCE((SELECT MAX(at) FROM entries "
                    "WHERE entries.case_id = cases.id AND type = 'status'), updated) "
                    "WHERE status IN ('closed', 'rejected')")
            if "scrubbed" not in have:
                self.db.execute("ALTER TABLE cases ADD COLUMN scrubbed TEXT NOT NULL DEFAULT ''")
            # 0.9.0 (RFC-0103 D10): accepted | no_response | '' -- nur bei closed gesetzt
            if "mark" not in have:
                self.db.execute("ALTER TABLE cases ADD COLUMN mark TEXT NOT NULL DEFAULT ''")
            # 0.10.0 (RFC-0103 D3): verantwortlich (ein Zuständiger des Bereichs) und
            # zugewiesen (irgendwer im Mandanten); leer = niemand
            for col in ("responsible", "assignee"):
                if col not in have:
                    self.db.execute(f"ALTER TABLE cases ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
            # 0.10.0 (D5): ein Eintrag kann intern sein -- nie für die meldende Person
            if "internal" not in {r[1] for r in self.db.execute("PRAGMA table_info(entries)")}:
                self.db.execute("ALTER TABLE entries ADD COLUMN internal INTEGER NOT NULL DEFAULT 0")
            # 0.13.0 (RFC-0105 Stufe 1): ein Spezialist darf an diesem Vorgang nicht mehr
            # laufen, bis ein Mensch es wieder zulässt
            if "spec_stop" not in have:
                self.db.execute("ALTER TABLE cases ADD COLUMN spec_stop INTEGER NOT NULL DEFAULT 0")
            # 0.13.0: Erstbearbeitung eines Bereichs durch einen Spezialisten (uid, leer = keiner)
            if "first_responder" not in {r[1] for r in self.db.execute("PRAGMA table_info(queues)")}:
                self.db.execute("ALTER TABLE queues ADD COLUMN first_responder TEXT NOT NULL DEFAULT ''")
            # 0.16.0 (RFC-0105 D9): die Ampel eines Bereichs für Spezialisten ('' = keine eigene)
            if "light" not in {r[1] for r in self.db.execute("PRAGMA table_info(queues)")}:
                self.db.execute("ALTER TABLE queues ADD COLUMN light TEXT NOT NULL DEFAULT ''")
            # 0.15.0 (RFC-0105 §6): Rückfragen -- eine Frage, eine Antwort; seq ist der Eintrag der Frage
            self.db.execute("CREATE TABLE IF NOT EXISTS consults (seq INTEGER PRIMARY KEY, case_id TEXT NOT NULL, "
                            "asked_by TEXT NOT NULL, asked_by_specialist INTEGER NOT NULL, target TEXT NOT NULL, "
                            "target_name TEXT NOT NULL, specialist INTEGER NOT NULL, at TEXT NOT NULL, "
                            "answer_seq INTEGER NOT NULL DEFAULT 0, answered TEXT NOT NULL DEFAULT '')")
            self.db.execute("CREATE INDEX IF NOT EXISTS consults_target ON consults(target, answered)")
            # 0.22.0 (RFC-0134 §5): ein Auftrag des Leiters steht in derselben Tabelle, Art `task`
            if "kind" not in {r[1] for r in self.db.execute("PRAGMA table_info(consults)")}:
                self.db.execute("ALTER TABLE consults ADD COLUMN kind TEXT NOT NULL DEFAULT 'consult'")
            # 0.23.0 (RFC-0134 §8): das Prüfmerkmal (Gründe, Komma) und ob der prüfende Spezialist
            # schon geliefert hat; je Bereich der Anteil der Stichprobe und der prüfende Spezialist
            for col, ddl in (("review_mark", "TEXT NOT NULL DEFAULT ''"), ("review_spec", "INTEGER NOT NULL DEFAULT 0")):
                if col not in {r[1] for r in self.db.execute("PRAGMA table_info(cases)")}:
                    self.db.execute(f"ALTER TABLE cases ADD COLUMN {col} {ddl}")
            for col, ddl in (("review_share", f"INTEGER NOT NULL DEFAULT {REVIEW_SHARE}"),
                             ("reviewer", "TEXT NOT NULL DEFAULT ''")):
                if col not in {r[1] for r in self.db.execute("PRAGMA table_info(queues)")}:
                    self.db.execute(f"ALTER TABLE queues ADD COLUMN {col} {ddl}")
            # 0.10.0 (D3): wer je verantwortlich oder zugewiesen war, liest weiter
            self.db.execute("CREATE TABLE IF NOT EXISTS involved (case_id TEXT NOT NULL, "
                            "uid TEXT NOT NULL, role TEXT NOT NULL, since TEXT NOT NULL, "
                            "PRIMARY KEY (case_id, uid, role))")
            # 0.30.0 (RFC-0152 Stufe 4, §6.3): Wiedervorlage am Tag (JJJJ-MM-TT), ihr Hinweis
            # und der Tag, an dem sie zuletzt fällig gemeldet wurde
            for col in ("resubmit", "resubmit_note", "resubmit_fired"):
                if col not in {r[1] for r in self.db.execute("PRAGMA table_info(cases)")}:
                    self.db.execute(f"ALTER TABLE cases ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
            # 0.31.0 (RFC-0152 Stufe 5, §7, D8): der Eltern-Vorgang eines Kind-Vorgangs (id)
            if "parent" not in {r[1] for r in self.db.execute("PRAGMA table_info(cases)")}:
                self.db.execute("ALTER TABLE cases ADD COLUMN parent TEXT NOT NULL DEFAULT ''")
            self.db.execute("CREATE INDEX IF NOT EXISTS cases_parent ON cases(parent)")
            # 0.31.0: Prozesse, die ein Zeitgeber startet -- je Kennung die Version und der nächste Lauf
            self.db.execute("CREATE TABLE IF NOT EXISTS process_starts (key TEXT PRIMARY KEY, "
                            "version INTEGER NOT NULL, next TEXT NOT NULL, every INTEGER NOT NULL, "
                            "runs INTEGER NOT NULL DEFAULT 0, last TEXT NOT NULL DEFAULT '')")
            # 0.28.0 (RFC-0152 Stufe 2, Weg 1): wer eine Rolle für eine Einheit hält --
            # eine Person oder ein Bereich; die Einheit ist die id im Zwilling
            self.db.execute("CREATE TABLE IF NOT EXISTS role_holders (unit TEXT NOT NULL, "
                            "role TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, "
                            "by TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (unit, role, kind, ref))")
            # 0.2.0 (RFC-0061 §5): Partner, Uebergaben in beide Richtungen,
            # und der Ausgang, aus dem bis zur Quittung wiederholt wird.
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS partners (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL DEFAULT '',
                out_key TEXT NOT NULL DEFAULT '', in_principal TEXT NOT NULL DEFAULT '',
                in_queue TEXT NOT NULL DEFAULT 'eingang', active INTEGER NOT NULL DEFAULT 1,
                created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS handovers (
                handover_id TEXT PRIMARY KEY, direction TEXT NOT NULL,
                case_id TEXT NOT NULL, partner_id TEXT NOT NULL,
                doc TEXT NOT NULL, sha256 TEXT NOT NULL, created TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS handovers_case ON handovers(case_id);
            CREATE TABLE IF NOT EXISTS outbox (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, partner_id TEXT NOT NULL,
                handover_id TEXT NOT NULL, doc TEXT NOT NULL, created TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '', acked TEXT NOT NULL DEFAULT '');
            -- 0.20.0 (RFC-0127 Stufe 1.5): Statuswechsel eines Vorgangs, den das
            -- Backend einer App eröffnet hat, an genau diese App (adressiert).
            -- In derselben Transaktion wie der Wechsel geschrieben, danach
            -- mindestens einmal veröffentlicht.
            CREATE TABLE IF NOT EXISTS event_outbox (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL,
                addressee TEXT NOT NULL, doc TEXT NOT NULL, created TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '', done TEXT NOT NULL DEFAULT '');
            """)

        self._members_schema()
        # 0.26.0 (RFC-0152 Stufe 1): Prozesse als BPMN, je Kennung unveränderliche Versionen
        with self.lock, self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS processes (key TEXT NOT NULL, version INTEGER NOT NULL, "
                            "name TEXT NOT NULL, xml BLOB NOT NULL, model TEXT NOT NULL, sha256 TEXT NOT NULL, "
                            "published TEXT NOT NULL, published_by TEXT NOT NULL, "
                            "published_by_name TEXT NOT NULL, PRIMARY KEY (key, version))")
        # 0.7.0: Bis 0.6.0 standen Anzeigenamen so da, wie das Gateway sie schickt --
        # prozentkodiert, sobald sie mehr als ASCII enthalten (RFC-0040 D4). Einmal
        # dekodieren; danach dekodiert die App beim Lesen der Kopfzeile.
        with self.lock, self.db:
            if self.db.execute("PRAGMA user_version").fetchone()[0] < 1:
                for table, col in (("cases", "reporter_name"), ("entries", "actor_name")):
                    for r in self.db.execute(f"SELECT rowid, {col} FROM {table} WHERE {col} LIKE '%\\%%' ESCAPE '\\'").fetchall():
                        self.db.execute(f"UPDATE {table} SET {col}=? WHERE rowid=?",
                                        (unquote(r[1]), r[0]))
                self.db.execute("PRAGMA user_version = 1")

    # ------------------------------------------- Zuständige (0.8.0, RFC-0103 D2)
    # Wer einen Bereich bearbeitet, pflegt der tenant_admin hier -- ohne „Rollen &
    # Rechte“. Grants von dort zählen zusätzlich (Who.may). Personen kennt die App nur,
    # wenn sie sie einmal geöffnet haben: ein Verzeichnis der Plattform bekommt sie nicht.
    MEMBER_KINDS = ("handler", "clearing")

    def _members_schema(self):
        with self.lock, self.db:
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS people (
                uid TEXT PRIMARY KEY, name TEXT NOT NULL, username TEXT NOT NULL DEFAULT '',
                seen TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS queue_members (
                queue TEXT NOT NULL, uid TEXT NOT NULL, kind TEXT NOT NULL,
                added_by TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (queue, uid));
            CREATE TABLE IF NOT EXISTS queue_log (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, queue TEXT NOT NULL,
                actor TEXT NOT NULL, action TEXT NOT NULL, uid TEXT NOT NULL, kind TEXT NOT NULL DEFAULT '');
            """)
            # 0.15.0 (RFC-0105 Stufe 3): wer die Tür der Spezialisten benutzt, ist ein Spezialist --
            # für die Grenzen der Rückfragen und die Auswahl, wen man fragen kann
            if "specialist" not in {r[1] for r in self.db.execute("PRAGMA table_info(people)")}:
                self.db.execute("ALTER TABLE people ADD COLUMN specialist INTEGER NOT NULL DEFAULT 0")

    def see_person(self, uid, name, username=""):
        """Wer die App öffnet, steht danach in der Auswahl für Zuständige."""
        if not uid:
            return
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO people (uid, name, username, seen) VALUES (?,?,?,?) "
                "ON CONFLICT(uid) DO UPDATE SET name=excluded.name, username=excluded.username, "
                "seen=excluded.seen", (uid, _clip(name, 120), _clip(username, 120), _now()))

    def mark_specialist(self, uid):
        with self.lock, self.db:
            self.db.execute("UPDATE people SET specialist=1 WHERE uid=? AND specialist=0", (uid,))

    def specialists(self):
        with self.lock:
            return {r["uid"] for r in self.db.execute("SELECT uid FROM people WHERE specialist=1")}

    def people(self):
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM people ORDER BY name")]

    def person_name(self, uid):
        with self.lock:
            r = self.db.execute("SELECT name FROM people WHERE uid=?", (uid,)).fetchone()
        return r["name"] if r else uid

    def members(self, queue):
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT m.*, COALESCE(p.name, m.uid) AS name, COALESCE(p.username, '') AS username "
                "FROM queue_members m LEFT JOIN people p ON p.uid = m.uid WHERE m.queue=? "
                "ORDER BY name", (queue,))]

    def memberships(self, uid):
        """{Bereich: handler|clearing} für diese Person."""
        if not uid:
            return {}
        with self.lock:
            return {r["queue"]: r["kind"] for r in self.db.execute(
                "SELECT queue, kind FROM queue_members WHERE uid=?", (uid,))}

    def set_member(self, queue, uid, kind, actor):
        if kind not in self.MEMBER_KINDS:
            raise Refused("Zuständig als Bearbeiter/in oder Clearing.")
        with self.lock, self.db:
            if not self.db.execute("SELECT 1 FROM queues WHERE id=?", (queue,)).fetchone():
                raise Refused("Diesen Bereich gibt es nicht.")
            if not self.db.execute("SELECT 1 FROM people WHERE uid=?", (uid,)).fetchone():
                raise Refused("Diese Person kennt die App noch nicht. Sie öffnet die App "
                              "Vorgänge einmal, danach steht sie in der Auswahl.")
            self.db.execute("INSERT INTO queue_members VALUES (?,?,?,?,?) "
                            "ON CONFLICT(queue, uid) DO UPDATE SET kind=excluded.kind, "
                            "added_by=excluded.added_by, at=excluded.at",
                            (queue, uid, kind, actor, _now()))
            self.db.execute("INSERT INTO queue_log (at, queue, actor, action, uid, kind) "
                            "VALUES (?,?,?,?,?,?)", (_now(), queue, actor, "set", uid, kind))

    def remove_member(self, queue, uid, actor):
        with self.lock, self.db:
            if self.db.execute("DELETE FROM queue_members WHERE queue=? AND uid=?",
                               (queue, uid)).rowcount:
                self.db.execute("INSERT INTO queue_log (at, queue, actor, action, uid) "
                                "VALUES (?,?,?,?,?)", (_now(), queue, actor, "remove", uid))

    def queue_log(self, limit=30):
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT l.*, COALESCE(p.name, l.uid) AS name, COALESCE(a.name, l.actor) AS actor_name "
                "FROM queue_log l LEFT JOIN people p ON p.uid = l.uid "
                "LEFT JOIN people a ON a.uid = l.actor ORDER BY seq DESC LIMIT ?", (limit,))]

    # ------------------------------------------------------------ Bereiche
    def queues(self):
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT * FROM queues ORDER BY id = ? DESC, title", (DEFAULT_QUEUE,))]

    def queue(self, qid):
        with self.lock:
            r = self.db.execute("SELECT * FROM queues WHERE id=?", (qid,)).fetchone()
        return dict(r) if r else None

    def add_queue(self, qid, title):
        qid = (qid or "").strip().lower()
        title = _clip((title or "").strip(), 80)
        if not QUEUE_ID.fullmatch(qid):
            raise Refused("Die Kennung eines Bereichs: Kleinbuchstaben, Ziffern "
                          "und Bindestrich, höchstens 40 Zeichen. Sie ist der "
                          "Kontext, den man in „Rollen & Rechte“ vergibt.")
        if not title:
            raise Refused("Ein Bereich braucht einen Titel.")
        with self.lock, self.db:
            if self.db.execute("SELECT 1 FROM queues WHERE id=?", (qid,)).fetchone():
                raise Refused(f"Den Bereich „{qid}“ gibt es schon.")
            self.db.execute("INSERT INTO queues (id, title, created) VALUES (?,?,?)", (qid, title, _now()))

    def set_first_responder(self, qid, uid):
        """0.13.0 (RFC-0105 §3.1): neue und hierher verschobene Vorgänge bekommt zuerst
        dieser Spezialist als Verantwortlichen. Leer = niemand. Ob uid ein Spezialist ist,
        weiß die App nicht -- sie kennt ihn wie jede Person, sobald er einmal da war."""
        uid = (uid or "").strip()
        with self.lock, self.db:
            if uid and not self.db.execute("SELECT 1 FROM people WHERE uid=?", (uid,)).fetchone():
                raise Refused("Diesen Spezialisten kennt die App noch nicht. Er meldet sich "
                              "beim ersten Lauf der App Spezialisten an; danach steht er in der Auswahl.")
            if not self.db.execute("UPDATE queues SET first_responder=? WHERE id=?",
                                   (uid, qid)).rowcount:
                raise Refused("Diesen Bereich gibt es nicht.")

    QUEUE_LIGHTS = ("", "green", "yellow", "red")

    def log_queue_action(self, queue, actor, action, kind=""):
        with self.lock, self.db:
            self.db.execute("INSERT INTO queue_log (at, queue, actor, action, uid, kind) "
                            "VALUES (?,?,?,?,?,?)", (_now(), queue, actor, action, "", kind))

    def set_queue_light(self, qid, light, actor):
        """0.16.0 (RFC-0105 D9, §8.5): die Ampel, mit der ein Spezialist an Vorgängen dieses
        Bereichs arbeitet -- er schickt sie als X-OAAP-Light an KI- und MCP-Gateway, die sie
        als Decke nehmen (nur verschärfen). Leer = keine eigene: es gelten die Decken der
        Schlüssel, wie der Mandant sie gesetzt hat."""
        light = (light or "").strip().lower()
        if light not in self.QUEUE_LIGHTS:
            raise Refused("Ampel: grün, gelb, rot oder keine eigene.")
        with self.lock, self.db:
            if not self.db.execute("UPDATE queues SET light=? WHERE id=?", (light, qid)).rowcount:
                raise Refused("Diesen Bereich gibt es nicht.")
            self.db.execute("INSERT INTO queue_log (at, queue, actor, action, uid, kind) "
                            "VALUES (?,?,?,?,?,?)", (_now(), qid, actor, "light", "", light or "-"))

    def set_queue_review(self, qid, share, reviewer, actor):
        """0.23.0 (RFC-0134 §8, D8): je Bereich der Anteil der Stichprobe (0–100 %) unter den
        Vorgängen, die der Leiter schließt, und ein Spezialist, der markierte Vorgänge prüft
        (leer = nur Menschen)."""
        try:
            share = int(str(share).strip().rstrip("%").strip())
        except ValueError:
            raise Refused("Stichprobe: eine Zahl von 0 bis 100.")
        if not 0 <= share <= 100:
            raise Refused("Stichprobe: eine Zahl von 0 bis 100.")
        reviewer = (reviewer or "").strip()
        with self.lock, self.db:
            if reviewer and not self.db.execute("SELECT 1 FROM people WHERE uid=? AND specialist=1",
                                                (reviewer,)).fetchone():
                raise Refused("Prüfen kann hier nur ein Spezialist, den die App schon kennt.")
            if not self.db.execute("UPDATE queues SET review_share=?, reviewer=? WHERE id=?",
                                   (share, reviewer, qid)).rowcount:
                raise Refused("Diesen Bereich gibt es nicht.")
            self.db.execute("INSERT INTO queue_log (at, queue, actor, action, uid, kind) "
                            "VALUES (?,?,?,?,?,?)", (_now(), qid, actor, "review", reviewer, f"{share}%"))

    def _first_responder(self, cid, queue):
        """Unter der Sperre: der Spezialist des Bereichs wird verantwortlich (intern vermerkt)."""
        r = self.db.execute("SELECT q.first_responder AS uid, p.name AS name FROM queues q "
                            "JOIN people p ON p.uid = q.first_responder WHERE q.id=? "
                            "AND q.first_responder != ''", (queue,)).fetchone()
        if not r:
            return ""
        self.db.execute("UPDATE cases SET responsible=?, spec_stop=0 WHERE id=?", (r["uid"], cid))
        self.db.execute("INSERT OR IGNORE INTO involved VALUES (?,?,?,?)",
                        (cid, r["uid"], "responsible", _now()))
        self._entry(cid, "system", "Automatisch", "role", r["name"],
                    {"role": "responsible", "from": "", "to": r["uid"], "first_responder": True},
                    internal=True)
        return r["uid"]

    def rename_queue(self, qid, title):
        title = _clip((title or "").strip(), 80)
        if not title:
            raise Refused("Ein Bereich braucht einen Titel.")
        with self.lock, self.db:
            if not self.db.execute("UPDATE queues SET title=? WHERE id=?",
                                   (title, qid)).rowcount:
                raise Refused("Diesen Bereich gibt es nicht.")

    # ------------------------------------------------------------ Vorgaenge
    def _number(self):
        year = time.strftime("%Y", time.gmtime())
        row = self.db.execute("SELECT n FROM counters WHERE year=?", (year,)).fetchone()
        n = (row["n"] if row else 0) + 1
        self.db.execute("INSERT OR REPLACE INTO counters VALUES (?,?)", (year, n))
        return f"V-{year}-{n:04d}"

    def create(self, *, kind, title, body, reporter, reporter_name,
               queue=DEFAULT_QUEUE, obj=None, attested=None, browser=None,
               allowed_kinds=KINDS, asserted=None, subkind=None, fields=None,
               delivered=None, process=None, version=None, start=None, start_via="form"):
        """Legt einen Vorgang an. `attested` kommt vom Gateway (oder, fuer
        einen in der App angelegten Vorgang, von der App selbst), `browser`
        vom Client -- getrennt gespeichert, Client-Felder gefiltert."""
        if kind not in allowed_kinds:
            raise Refused("Unbekannte Art.")
        title = (title or "").strip()
        if not title:
            raise Refused("Bitte einen Betreff angeben.")
        if len(title) > TITLE_MAX or len(body or "") > BODY_MAX:
            raise Refused(f"Betreff höchstens {TITLE_MAX}, Beschreibung höchstens "
                          f"{BODY_MAX} Zeichen.")
        if not reporter:
            raise Refused("Ohne angemeldete Person kein Vorgang.")
        ok_kind, ok_id = "", ""
        if isinstance(obj, dict) and obj.get("id"):
            ok_kind = _clip(obj.get("kind"), 40).strip()
            ok_id = _clip(obj.get("id"), 200).strip()
        tech = {"attested": dict(attested or {})}
        if asserted:
            # §3.2: was die App ueber eine Person SAGT -- nicht beglaubigt,
            # und so gespeichert, dass es niemand dafuer haelt
            tech["asserted"] = {k: _clip(v, 120) for k, v in asserted.items() if v}
        if isinstance(browser, dict):
            tech["browser"] = {k: _clip(browser.get(k), n)
                               for k, n in BROWSER_FIELDS.items() if browser.get(k)}
        sub, flds = check_fields(subkind, fields)
        if sub:
            tech["subkind"], tech["fields"] = sub, flds
        pm = None
        if process:
            # 0.26.0 (RFC-0152 §4): mit Prozess ist die Unterart die Kennung des Prozesses,
            # und statt freier Felder wächst der getypte Kontext
            if sub:
                raise Refused("Ein Vorgang hat entweder einen Prozess oder freie Felder.")
            pm = self.process(process, version)
            if not pm:
                raise Refused("Diesen Prozess gibt es nicht.")
            if start_via == "gate":
                # 0.31.0 (Stufe 5): ein Start mit Nachricht -- eine Lieferung durch ein Tor
                if prozess.start_trigger(pm["model"]) != "message":
                    raise Refused("Dieser Prozess startet nicht durch ein Tor (Start mit Nachricht).")
                st0 = pm["model"]["steps"][pm["model"]["start"]]
                start, errs = prozess.check_values(pm["model"], prozess.gate_values(pm["model"], start),
                                                   st0.get("writes") or [f["name"] for f in pm["model"]["fields"]],
                                                   self._codes())
                miss = prozess.missing(pm["model"], st0, start)
                if errs or miss:
                    raise Refused("Für den Prozess: " + "; ".join(
                        errs + [f"{prozess.field(pm['model'], n)['label']} fehlt" for n in miss]))
            elif start_via == "timer":
                if prozess.start_trigger(pm["model"]) != "timer":
                    raise Refused("Dieser Prozess startet nicht durch einen Zeitgeber.")
            elif start_via == "app":
                # 0.33.0 (V23): created in the app -- the fields of the start and of the
                # first task, so the person enters what they know when they create it.
                # Checked like any form; required fields are the task's business, later.
                if start:
                    st0 = pm["model"]["steps"][pm["model"]["start"]]
                    ft = prozess.first_task(pm["model"]) or {}
                    allowed = list(st0.get("writes") or []) + [n for n in ft.get("writes") or ()
                                                                if n not in (st0.get("writes") or ())]
                    start, errs = prozess.check_values(pm["model"], start, allowed, self._codes())
                    if errs:
                        raise Refused("Bitte prüfen: " + "; ".join(errs))
            elif start and not prozess.start_form(pm["model"]):
                raise Refused("Dieser Prozess hat kein öffentliches Startformular.")
            tech["subkind"] = pm["key"]
            tech["context"] = {}
            tech["process"] = {"key": pm["key"], "version": pm["version"], "name": pm["name"],
                               "at": "", "since": "", "done": ""}
        if delivered:
            # 0.21.0 (RFC-0135): die technischen Felder einer Lieferung durch ein
            # Tor -- geprueft gegen die Feldliste des Tors, nicht beglaubigt
            tech["delivered"] = {str(k)[:40]: _clip(v, 2000) for k, v in delivered.items()}
        reason = {"gate": "Lieferung durch das Tor", "timer": "Start durch den Zeitgeber",
                  "app": "Angaben beim Anlegen"}.get(
            start_via, "Startformular der Webseite")
        with self.lock, self.db:
            return self._create_in(kind, title, body, reporter, reporter_name, queue, ok_kind, ok_id,
                                   attested, tech, pm, start, reason)

    def _create_in(self, kind, title, body, reporter, reporter_name, queue, ok_kind, ok_id,
                   attested, tech, pm, start, reason, parent="", cid=None):
        """In der Sperre: den Vorgang schreiben und seinen Prozess starten. 0.31.0: auch
        für einen Kind-Vorgang (`parent`), den ein Aufruf im Eltern-Vorgang anlegt."""
        cid = cid or str(uuid.uuid4())
        at = _now()
        if not self.db.execute("SELECT 1 FROM queues WHERE id=?", (queue,)).fetchone():
            queue = DEFAULT_QUEUE
        number = self._number()
        self.db.execute(
            "INSERT INTO cases (id, number, kind, title, body, status, queue, "
            "reporter, reporter_name, object_kind, object_id, source_instance, "
            "source_app, tech, created, updated, parent) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, number, kind, title, body or "", "new", queue,
             reporter, _clip(reporter_name, 120), ok_kind, ok_id,
             _clip((attested or {}).get("instance"), 80),
             _clip((attested or {}).get("app"), 80),
             json.dumps(tech, ensure_ascii=False), at, at, parent or ""))
        self._entry(cid, reporter, reporter_name, "created", "",
                    {"queue": queue})
        if pm:
            st = dict(tech["process"])
            ctx = {}
            if start:
                # Stufe 3: was das Startformular schrieb, ein Eintrag wie jede Änderung
                # (0.31.0: ebenso eine Lieferung durch ein Tor oder die Felder eines Aufrufs)
                self._write_context(cid, ctx, start, pm["model"]["start"], reporter, reporter_name,
                                    reason)
            self._go(cid, "new", pm["model"], st, ctx, pm["model"]["start"], None,
                     reporter, reporter_name)
        self._first_responder(cid, queue)
        return {"id": cid, "number": number}

    def _entry(self, cid, actor, actor_name, typ, text, data=None, internal=False):
        self.db.execute(
            "INSERT INTO entries (case_id, at, actor, actor_name, type, text, data, internal) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (cid, _now(), actor, _clip(actor_name, 120), typ, text or "",
             json.dumps(data or {}, ensure_ascii=False), 1 if internal else 0))
        self.db.execute("UPDATE cases SET updated=? WHERE id=?", (_now(), cid))
        if self.events and typ == "status" and (data or {}).get("to"):
            self._status_event(cid, data)
        # 0.31.0 (Stufe 5, §7): ein Kind-Vorgang, der fertig ist, gibt sein Ergebnis zurück;
        # ein Eltern-Vorgang, der endet, sagt es seinen offenen Kindern
        if typ == "status" and (data or {}).get("to") in ("answered",) + ENDED \
                and (data or {}).get("mark") != "returned":
            self._child_status(cid, data["to"], text or "")

    EVENT_TYPE = "app.vorgaenge.case.statuschanged.v1"

    def _status_event(self, cid, data):
        """RFC-0127 D12, erstes Paar: nur ein Vorgang aus dem Backend einer App
        (`submitted_by` beglaubigt = app:<Instanz>) meldet seinen Status zurück,
        und nur an diese Instanz. Dünn: Nummer, von, nach, das Objekt der App."""
        c = self.db.execute("SELECT number, object_kind, object_id, source_instance, tech "
                            "FROM cases WHERE id=?", (cid,)).fetchone()
        if not c or not c["source_instance"]:
            return
        att = (json.loads(c["tech"] or "{}").get("attested") or {})
        if att.get("submitted_by") != f"app:{c['source_instance']}":
            return
        payload = {"case": c["number"], "from": data.get("from") or "", "to": data["to"]}
        if c["object_id"]:
            payload["object"] = {"kind": c["object_kind"], "id": c["object_id"]}
        doc = {"type": self.EVENT_TYPE, "subject": c["number"],
               "oaapto": f"instance:{c['source_instance']}", "data": payload}
        self.db.execute("INSERT INTO event_outbox (case_id, addressee, doc, created) "
                        "VALUES (?,?,?,?)", (cid, c["source_instance"],
                                             json.dumps(doc, ensure_ascii=False), _now()))

    def event_outbox_due(self, now=None):
        now = now or time.time()
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT * FROM event_outbox WHERE done='' AND next_try<=? ORDER BY seq", (now,))]

    def event_outbox_result(self, seq, outcome, error="", now=None):
        """outcome: 'sent' (202), 'refused' (die Plattform sagt endgültig nein --
        kein zweiter Versuch, der Grund bleibt stehen) oder 'retry'."""
        now = now or time.time()
        with self.lock, self.db:
            if outcome in ("sent", "refused"):
                self.db.execute("UPDATE event_outbox SET done=?, last_error=?, attempts=attempts+1 "
                                "WHERE seq=?", (f"{outcome} {_now()}", _clip(error, 300), seq))
            else:
                n = self.db.execute("SELECT attempts FROM event_outbox WHERE seq=?",
                                    (seq,)).fetchone()["attempts"] + 1
                # 5 s, 10, 20 ... höchstens eine Stunde
                self.db.execute("UPDATE event_outbox SET attempts=?, next_try=?, last_error=? "
                                "WHERE seq=?", (n, now + min(3600, 5 * 2 ** (n - 1)),
                                                _clip(error, 300), seq))

    def get(self, number):
        with self.lock:
            r = self.db.execute("SELECT * FROM cases WHERE number=?", (number,)).fetchone()
            if not r:
                return None
            c = dict(r)
            c["tech"] = json.loads(c["tech"] or "{}")
            c["entries"] = [dict(e, data=json.loads(e["data"] or "{}")) for e in
                            self.db.execute("SELECT * FROM entries WHERE case_id=? "
                                            "ORDER BY seq", (c["id"],))]
            c["observers"] = [o["queue"] for o in self.db.execute(
                "SELECT queue FROM observers WHERE case_id=? ORDER BY queue", (c["id"],))]
            # 0.10.0 (D3): alle, die je verantwortlich oder zugewiesen waren
            # 0.15.0 (§6): Befragte nur, solange der Vorgang offen ist
            c["involved"] = sorted({r["uid"] for r in self.db.execute(
                "SELECT uid, role FROM involved WHERE case_id=?", (c["id"],))
                if r["role"] not in ("consulted", "tasked") or c["status"] not in ENDED})
            c["review_reasons"] = [x for x in (c.get("review_mark") or "").split(",") if x]
            c["consults"] = [dict(r) for r in self.db.execute(
                "SELECT * FROM consults WHERE case_id=? ORDER BY seq", (c["id"],))]
            # 0.31.0 (Stufe 5, §7): Eltern-Vorgang und Kind-Vorgänge
            p = self.db.execute("SELECT number, title, status, queue FROM cases WHERE id=?",
                                (c.get("parent") or "",)).fetchone()
            c["parent_case"] = dict(p) if p else None
            c["children"] = [dict(r) for r in self.db.execute(
                "SELECT id, number, title, status, queue, created FROM cases WHERE parent=? ORDER BY created",
                (c["id"],))]
        return c

    def listing(self, *, queues=(), reporter=None, open_only=True, person=None, involved=None):
        """Vorgaenge in diesen Bereichen ODER von dieser Person -- nur das,
        was der Aufrufer sehen darf, wird ueberhaupt gefragt."""
        conds, args = [], []
        if queues:
            conds.append(f"queue IN ({','.join('?' * len(queues))})")
            args += list(queues)
            conds.append("id IN (SELECT case_id FROM observers WHERE queue IN "
                         f"({','.join('?' * len(queues))}))")
            args += list(queues)
        if reporter:
            conds.append("reporter=?")
            args.append(reporter)
        if person:
            # 0.10.0 (D3): jetzt verantwortlich oder zugewiesen
            # 0.15.0 (§6): und offene Rückfragen an mich
            conds.append("responsible=? OR assignee=? OR id IN (SELECT case_id FROM consults "
                         "WHERE target=? AND answered='')")
            args += [person, person, person]
        if involved:
            # 0.11.0 (RFC-0103 D6): wer je beteiligt war, findet den Vorgang in der Übersicht
            conds.append("id IN (SELECT case_id FROM involved WHERE uid=?)")
            args.append(involved)
        if not conds:
            return []
        sql = "SELECT * FROM cases WHERE (" + " OR ".join(conds) + ")"
        if open_only:
            sql += f" AND status IN ({','.join('?' * len(OPEN))})"
            args += list(OPEN)
        sql += " ORDER BY updated DESC LIMIT 500"
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    MINE_COLS = "number, title, status, mark, object_kind, object_id, updated"

    def status_of(self, numbers, reporter):
        """0.6.0: Status der eigenen Vorgänge -- nur die, die diese Person gemeldet hat.
        0.9.0: je Nummer die Zeile (Status, Markierung, Bezug, Betreff, letzte Änderung)."""
        numbers = [n for n in numbers if isinstance(n, str) and n][:50]
        if not numbers or not reporter or reporter == REMOVED:
            return {}
        with self.lock:
            rows = self.db.execute(
                f"SELECT {self.MINE_COLS} FROM cases WHERE reporter=? AND number IN "
                f"({','.join('?' * len(numbers))})", (reporter, *numbers)).fetchall()
        return {r["number"]: dict(r) for r in rows}

    def mine(self, reporter, limit=200):
        """0.9.0 (RFC-0103 D8): alle eigenen Meldungen, neueste zuerst, höchstens 200 --
        damit der Chat seine Gespräche mit einem Aufruf färbt."""
        if not reporter or reporter == REMOVED:
            return []
        with self.lock:
            return [dict(r) for r in self.db.execute(
                f"SELECT {self.MINE_COLS} FROM cases WHERE reporter=? "
                "ORDER BY updated DESC, number DESC LIMIT ?", (reporter, int(limit)))]

    # ------------------------------- die meldende Person nimmt ab (0.9.0, RFC-0103 D10)
    def accept(self, c, actor, actor_name):
        """„Lösung passt“: beantwortet -> geschlossen mit der Markierung accepted. Nur die
        meldende Person (die Prüfung steht HIER, damit Seite und Chat-Weg dieselbe ist)."""
        if not actor or c["reporter"] != actor:
            raise Refused("Abnehmen kann nur, wer den Vorgang gemeldet hat.")
        if c["status"] != "answered":
            raise Refused("Abnehmen geht nur bei einem beantworteten Vorgang.")
        with self.lock, self.db:
            if not self.db.execute(
                    "UPDATE cases SET status='closed', mark='accepted', ended=? "
                    "WHERE id=? AND status='answered'", (_now(), c["id"])).rowcount:
                raise Refused("Der Vorgang wurde inzwischen geändert. Bitte neu laden.")
            self._entry(c["id"], actor, actor_name, "status", "Lösung passt.",
                        {"from": "answered", "to": "closed", "mark": "accepted"})

    def not_fitting(self, c, actor, actor_name, text):
        """„Passt nicht“: beantwortet -> wieder offen, mit einem Kommentar (Pflicht)."""
        if not actor or c["reporter"] != actor:
            raise Refused("Das kann nur, wer den Vorgang gemeldet hat.")
        if c["status"] != "answered":
            raise Refused("Das geht nur bei einem beantworteten Vorgang.")
        text = (text or "").strip()
        if not text:
            raise Refused("Bitte schreib dazu, was nicht passt.")
        if len(text) > BODY_MAX:
            raise Refused(f"Höchstens {BODY_MAX} Zeichen.")
        with self.lock, self.db:
            if not self.db.execute(
                    "UPDATE cases SET status='reopened', mark='', ended='' "
                    "WHERE id=? AND status='answered'", (c["id"],)).rowcount:
                raise Refused("Der Vorgang wurde inzwischen geändert. Bitte neu laden.")
            self._entry(c["id"], actor, actor_name, "status", text,
                        {"from": "answered", "to": "reopened", "mark": "not_fitting"})

    def close_unanswered(self, days=ACCEPT_DAYS, now=None):
        """RFC-0103 D11: ein beantworteter Vorgang ohne jede Bewegung seit `days` Tagen
        schließt sich -- mit der Markierung no_response, nie accepted (Köder 7).
        „Bewegung“ ist jeder Eintrag (cases.updated). Gibt die Nummern zurück."""
        now = now or time.time()
        cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - int(days) * 86400))
        done = []
        with self.lock, self.db:
            for r in self.db.execute("SELECT id, number FROM cases WHERE status='answered' "
                                     "AND updated <= ?", (cutoff,)).fetchall():
                if self.db.execute("UPDATE cases SET status='closed', mark='no_response', ended=? "
                                   "WHERE id=? AND status='answered'", (_now(), r["id"])).rowcount:
                    self._entry(r["id"], "system", "Automatisch", "status",
                                f"Nach {days} Tagen ohne Rückmeldung geschlossen.",
                                {"from": "answered", "to": "closed", "mark": "no_response"})
                    done.append(r["number"])
        return done

    def comment(self, c, actor, actor_name, text, internal=False):
        """0.10.0: `internal` -- nur für die Bearbeitenden (wer darf, prüft der Aufrufer).
        Antwortet die meldende Person auf eine Rückfrage, geht der Vorgang von selbst
        zurück nach „in Arbeit“ (RFC-0103 §3)."""
        text = (text or "").strip()
        if not text:
            raise Refused("Ein leerer Kommentar wird nicht gespeichert.")
        if len(text) > BODY_MAX:
            raise Refused(f"Höchstens {BODY_MAX} Zeichen.")
        with self.lock, self.db:
            self._entry(c["id"], actor, actor_name, "comment", text, internal=internal)
            if (not internal and actor and actor == c["reporter"]
                    and c["status"] == "waiting_reporter"
                    and self.db.execute("UPDATE cases SET status='in_progress' WHERE id=? "
                                        "AND status='waiting_reporter'", (c["id"],)).rowcount):
                self._entry(c["id"], "system", "Automatisch", "status",
                            "Die Meldende hat geantwortet.",
                            {"from": "waiting_reporter", "to": "in_progress"})

    def set_status(self, c, actor, actor_name, new, text=""):
        if new not in NEXT.get(c["status"], ()):
            raise Refused(f"Von „{STATUS_LABEL.get(c['status'], c['status'])}“ "
                          f"geht es nicht nach „{STATUS_LABEL.get(new, new)}“.")
        text = (text or "").strip()
        if new == "rejected" and not text:
            raise Refused("Eine Ablehnung braucht eine Begründung.")
        with self.lock, self.db:
            # Q6: die Frist laeuft ab dem Abschluss, und ein Wiederoeffnen
            # haelt sie an
            ended = _now() if new in ENDED else ""
            # 0.9.0: wer ohne die meldende Person schließt, lässt die Markierung leer
            if not self.db.execute("UPDATE cases SET status=?, ended=?, mark='' WHERE id=? AND status=?",
                                   (new, ended, c["id"], c["status"])).rowcount:
                raise Refused("Der Vorgang wurde inzwischen geändert. Bitte neu laden.")
            self._entry(c["id"], actor, actor_name, "status", text,
                        {"from": c["status"], "to": new})

    # ------------------------- verantwortlich und zugewiesen (0.10.0, RFC-0103 D3)
    ROLE_WORD = {"responsible": "verantwortlich", "assignee": "zugewiesen"}

    def set_role(self, c, role, uid, actor, actor_name):
        """Setzt `responsible` oder `assignee` (leer = niemand). Ob die Person das darf
        und ob die neue Person passt (verantwortlich: ein Zuständiger des Bereichs),
        prüft der Aufrufer -- dort stehen die Rechte. Hier: es gibt die Person, und
        jeder Wechsel ist ein Eintrag im Verlauf; wer es war, liest weiter."""
        if role not in self.ROLE_WORD:
            raise Refused("Rolle: verantwortlich oder zugewiesen.")
        uid = (uid or "").strip()
        if c["status"] in ENDED:
            raise Refused("Ein beendeter Vorgang bekommt niemanden mehr zugeteilt.")
        if uid == c.get(role, ""):
            raise Refused(f"Das ist schon so ({self.ROLE_WORD[role]}).")
        with self.lock, self.db:
            name = ""
            if uid:
                r = self.db.execute("SELECT name FROM people WHERE uid=?", (uid,)).fetchone()
                if not r:
                    raise Refused("Diese Person kennt die App noch nicht. Sie öffnet die App "
                                  "Vorgänge einmal, danach steht sie in der Auswahl.")
                name = r["name"]
            if not self.db.execute(f"UPDATE cases SET {role}=? WHERE id=? AND {role}=?",
                                   (uid, c["id"], c.get(role, ""))).rowcount:
                raise Refused("Der Vorgang wurde inzwischen geändert. Bitte neu laden.")
            if uid:
                self.db.execute("INSERT OR IGNORE INTO involved VALUES (?,?,?,?)",
                                (c["id"], uid, role, _now()))
            # intern: wer bearbeitet, ist Sache der Bearbeitenden (die Meldende sieht auch die
            # Zeile „Verantwortlich / Zugewiesen“ nicht)
            self._entry(c["id"], actor, actor_name, "role", name,
                        {"role": role, "from": c.get(role, ""), "to": uid}, internal=True)

    # ------------------------------ Spezialisten (0.13.0, RFC-0105 Stufe 1)
    SPEC_KINDS = ("note", "tool", "end", "plan", "draft")
    # 0.14.0 (RFC-0105 Stufe 2): was ein Mensch freigeben muss -- ein geplanter Aufruf
    # (Werkzeug + Argumente) oder ein Entwurf an die meldende Person
    WAITING = ("plan", "draft")

    @staticmethod
    def plan_hash(kind, data, text):
        """Der Hash, an den eine Freigabe gebunden ist (§7.1): genau dieser Aufruf, genau dieser Text."""
        doc = ({"tool": data.get("tool"), "arguments": data.get("arguments") or {}} if kind == "plan"
               else {"draft": text})
        return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False,
                                         separators=(",", ":")).encode()).hexdigest()

    def turn(self, uid):
        """Offene Vorgänge, für die uid verantwortlich ist und an denen kein Stopp hängt --
        mit dem letzten Eintrag, damit der Spezialist sieht, ob seit seinem Lauf etwas kam."""
        with self.lock:
            rows = self.db.execute(
                f"SELECT * FROM cases WHERE responsible=? AND spec_stop=0 AND status IN "
                f"({','.join('?' * len(OPEN))}) ORDER BY updated LIMIT 200", [uid] + list(OPEN)).fetchall()
            out = []
            for c in rows:
                # 0.23.1 (Befund bec 26.11.): eine Zuweisung AN uid durch jemand anderen zählt als
                # Neues -- vorher weckte nur ein Kommentar; andere Rollenwechsel (auch die eigene
                # Rückgabe) bleiben außen vor
                last = self.db.execute("SELECT seq, actor, type, at FROM entries WHERE case_id=? "
                                       "AND (type != 'role' OR (json_extract(data, '$.to') = ? "
                                       "AND actor != ?)) ORDER BY seq DESC LIMIT 1",
                                       (c["id"], uid, uid)).fetchone()
                runs = self.db.execute("SELECT COUNT(DISTINCT json_extract(data, '$.run')) FROM entries "
                                       "WHERE case_id=? AND actor=? AND type='spec'", (c["id"], uid)).fetchone()[0]
                out.append({"number": c["number"], "title": c["title"], "status": c["status"],
                            "queue": c["queue"], "updated": c["updated"], "runs": runs,
                            "last": dict(last) if last else None})
            # 0.23.0 (RFC-0134 §8): markierte Vorgänge der Bereiche, die uid prüft -- erst, wenn
            # niemand mehr daran arbeitet (beendet oder zurückgegeben), nie die eigenen
            for r in self.db.execute(
                    "SELECT c.number, c.title, c.status, c.queue, c.updated FROM cases c JOIN queues q "
                    "ON q.id = c.queue WHERE q.reviewer=? AND c.review_mark != '' AND c.review_spec=0 "
                    "AND c.responsible != ? AND (c.responsible = '' OR c.status IN ('closed', 'rejected')) "
                    "AND NOT EXISTS (SELECT 1 FROM entries e WHERE e.case_id = c.id AND e.actor = ? AND "
                    "e.type = 'status' AND json_extract(e.data, '$.mark') = 'closed_by_lead') "
                    "ORDER BY c.updated LIMIT 50", (uid, uid, uid)).fetchall():
                out.append({"number": r["number"], "title": r["title"], "status": r["status"],
                            "queue": r["queue"], "updated": r["updated"], "review": 1})
            # 0.15.0 (§3.4/§6): offene Rückfragen an uid -- je eine, mit der Frage
            for r in self.db.execute(
                    f"SELECT k.seq, k.kind, k.asked_by, c.number, c.title, c.status, c.queue, c.updated FROM consults k "
                    f"JOIN cases c ON c.id = k.case_id WHERE k.target=? AND k.answered='' AND c.spec_stop=0 "
                    f"AND c.status IN ({','.join('?' * len(OPEN))}) ORDER BY k.seq LIMIT 50",
                    [uid] + list(OPEN)).fetchall():
                out.append({"number": r["number"], "title": r["title"], "status": r["status"],
                            "queue": r["queue"], "updated": r["updated"],
                            ("task" if r["kind"] == "task" else "consult"): r["seq"]})
        return out

    def spec_entry(self, c, uid, name, kind, text, data):
        """Ein Schritt eines Laufs, immer intern: note (Modelltext), tool (Aufruf, gekürzt),
        end (warum der Lauf endete). Nur, wer verantwortlich ist; nach einem Stopp nur noch end."""
        if kind not in self.SPEC_KINDS:
            raise Refused("Art des Eintrags: note, tool oder end.")
        text = (text or "").strip()
        if len(text) > BODY_MAX:
            text = text[:BODY_MAX - 1] + "…"
        if not text:
            raise Refused("Ein leerer Eintrag wird nicht gespeichert.")
        data = {k: v for k, v in (data or {}).items() if FIELD_KEY.match(str(k)) and _plain(v)}
        if len(json.dumps(data, ensure_ascii=False)) > FIELDS_MAX:
            raise Refused("Die Angaben zum Schritt sind zu groß.")
        data["kind"] = kind
        with self.lock, self.db:
            r = self.db.execute("SELECT responsible, spec_stop, status FROM cases WHERE id=?",
                                (c["id"],)).fetchone()
            if not r or r["responsible"] != uid:
                raise Refused("Schreiben darf hier nur, wer verantwortlich ist.")
            if r["status"] in ENDED:
                raise Refused("Der Vorgang ist beendet.")
            if r["spec_stop"] and kind != "end":
                raise Refused("An diesem Vorgang ist der Spezialist angehalten.")
            if kind in self.WAITING:
                if kind == "plan" and not data.get("tool"):
                    raise Refused("Ein geplanter Aufruf nennt sein Werkzeug.")
                # der Hash entsteht hier, nicht beim Spezialisten: Vorgänge bindet die Freigabe
                data["sha256"] = self.plan_hash(kind, data, text)
            self._entry(c["id"], uid, name, "spec", text, data, internal=True)
            # 0.23.0 (RFC-0134 §8): die Plattform markiert, ohne den Leiter zu fragen
            if kind == "end" and data.get("reason") == "limit":
                self._mark(c["id"], "limit", "", "system", "Automatisch")
            if kind == "tool" and data.get("lifted_by"):
                self._mark(c["id"], "lifted", f"{data.get('tool') or ''} lief ohne Einzelfreigabe "
                                              f"(aufgehoben von {data['lifted_by']}).", "system", "Automatisch")
            if kind in self.WAITING and "waiting_approval" in NEXT.get(r["status"], ()):
                self.db.execute("UPDATE cases SET status='waiting_approval' WHERE id=?", (c["id"],))
                self._entry(c["id"], uid, name, "status", "",
                            {"from": r["status"], "to": "waiting_approval"}, internal=True)

    def decide(self, c, seq, ok, actor, actor_name, text="", signer=None):
        """§7.1/§7.2: ein Mensch gibt einen geplanten Aufruf oder einen Entwurf frei -- oder nicht.
        Nie der Spezialist selbst, nie zweimal. Ein freigegebener Entwurf wird öffentlich (im
        Namen des Spezialisten, mit der freigebenden Person). Danach ist der Spezialist wieder dran."""
        with self.lock, self.db:
            e = self.db.execute("SELECT * FROM entries WHERE seq=? AND case_id=? AND type='spec'",
                                (seq, c["id"])).fetchone()
            data = json.loads(e["data"] or "{}") if e else {}
            if not e or data.get("kind") not in self.WAITING:
                raise Refused("Diesen geplanten Schritt gibt es nicht.")
            if e["actor"] == actor:
                raise Refused("Seinen eigenen Plan gibt niemand selbst frei.")
            if self.db.execute("SELECT 1 FROM entries WHERE case_id=? AND type='approval' AND "
                               "json_extract(data, '$.plan')=?", (c["id"], seq)).fetchone():
                raise Refused("Darüber ist schon entschieden.")
            if self.plan_hash(data["kind"], data, e["text"]) != data.get("sha256"):
                raise Refused("Der Plan wurde verändert; so wird er nicht freigegeben.")
            r = self.db.execute("SELECT status FROM cases WHERE id=?", (c["id"],)).fetchone()
            if r["status"] in ENDED:
                raise Refused("Der Vorgang ist beendet.")
            adata = {"plan": seq, "sha256": data["sha256"], "ok": bool(ok), "kind": data["kind"]}
            if ok and data["kind"] == "plan" and signer:
                # 0.16.0 (RFC-0105 §7.1): die Freigabe, unterschrieben -- das MCP-Gateway prüft
                # sie selbst (Sicht mit approval=signed), genau diesen Aufruf, genau einmal
                adata["token"] = signer({"case": c["number"], "case_id": c["id"], "plan": seq,
                                         "tool": data.get("tool") or "",
                                         "arguments": data.get("arguments") or {}, "by": actor_name})
            self._entry(c["id"], actor, actor_name, "approval", _clip((text or "").strip(), 2000),
                        adata, internal=True)
            if ok and data["kind"] == "draft":
                self._entry(c["id"], e["actor"], e["actor_name"], "comment", e["text"],
                            {"draft": seq, "approved_by": actor_name}, internal=False)
            if r["status"] == "waiting_approval":
                self.db.execute("UPDATE cases SET status='in_progress' WHERE id=?", (c["id"],))
                self._entry(c["id"], actor, actor_name, "status", "",
                            {"from": "waiting_approval", "to": "in_progress"}, internal=True)

    def give_back(self, c, uid, name, reason, run=""):
        """RFC-0105 §7.3: zurück an die Menschen des Bereichs -- verantwortlich leer, Status
        Klärung (wo erlaubt), ein interner Eintrag mit dem Grund."""
        reason = _clip((reason or "").strip(), 2000) or "zurückgegeben"
        with self.lock, self.db:
            r = self.db.execute("SELECT responsible, status FROM cases WHERE id=?", (c["id"],)).fetchone()
            if not r or r["responsible"] != uid:
                raise Refused("Zurückgeben kann nur, wer verantwortlich ist.")
            self.db.execute("UPDATE cases SET responsible='' WHERE id=?", (c["id"],))
            self._entry(c["id"], uid, name, "role", "",
                        {"role": "responsible", "from": uid, "to": "", "given_back": True}, internal=True)
            self._entry(c["id"], uid, name, "spec", reason,
                        {"kind": "end", "reason": "gave_back", "run": _clip(run, 40)}, internal=True)
            new = "triage" if "triage" in NEXT.get(r["status"], ()) else ""
            if new:
                self.db.execute("UPDATE cases SET status=? WHERE id=?", (new, c["id"]))
                self._entry(c["id"], uid, name, "status", "",
                            {"from": r["status"], "to": new}, internal=True)

    # --------------------------------------- Rückfragen (0.15.0, RFC-0105 Stufe 3, §6)
    def consultable(self, c, asker):
        """Wen man an diesem Vorgang fragen kann: die Zuständigen des Bereichs und alle
        Spezialisten -- nicht sich selbst, nicht die meldende Person."""
        with self.lock:
            rows = self.db.execute(
                "SELECT p.uid, p.name, p.specialist FROM people p WHERE p.specialist=1 OR p.uid IN "
                "(SELECT uid FROM queue_members WHERE queue=?) ORDER BY p.specialist, p.name",
                (c["queue"],)).fetchall()
        return [{"uid": r["uid"], "name": r["name"], "specialist": bool(r["specialist"])}
                for r in rows if r["uid"] not in (asker, c["reporter"])]

    def consult(self, c, asker, asker_name, target, text, data=None, as_handler=False):
        """Eine Rückfrage (§6): eine Frage, eine Antwort; die Befragten werden nie verantwortlich.
        Fragen darf, wer verantwortlich ist -- ein Mensch des Bereichs auch sonst (`as_handler`,
        das prüft der Aufrufer). Grenzen (§5): höchstens CONSULT_SPECIALISTS_MAX Rückfragen an
        Spezialisten je Vorgang, und nach SPEC_TO_SPEC_IN_ROW Antworten von Spezialisten auf
        Spezialisten ist ein Mensch dran."""
        text = (text or "").strip()
        if not text:
            raise Refused("Eine Rückfrage ohne Frage wird nicht gespeichert.")
        if len(text) > BODY_MAX:
            raise Refused(f"Höchstens {BODY_MAX} Zeichen.")
        target = (target or "").strip()
        data = {k: v for k, v in (data or {}).items() if k in ("run", "assistant") and isinstance(v, str)}
        with self.lock, self.db:
            r = self.db.execute("SELECT responsible, spec_stop, status, reporter, queue FROM cases WHERE id=?",
                                (c["id"],)).fetchone()
            if not r or r["status"] in ENDED:
                raise Refused("Der Vorgang ist beendet.")
            if r["responsible"] != asker and not as_handler:
                raise Refused("Rückfragen stellt, wer verantwortlich ist.")
            specs = {x["uid"] for x in self.db.execute("SELECT uid FROM people WHERE specialist=1")}
            if asker in specs and r["spec_stop"]:
                raise Refused("An diesem Vorgang ist der Spezialist angehalten.")
            p = self.db.execute("SELECT name FROM people WHERE uid=?", (target,)).fetchone()
            member = self.db.execute("SELECT 1 FROM queue_members WHERE queue=? AND uid=?",
                                     (r["queue"], target)).fetchone()
            if not p or target in (asker, r["reporter"]) or not (target in specs or member):
                raise Refused("Fragen kann man die Zuständigen des Bereichs und die Spezialisten.")
            if self.db.execute("SELECT 1 FROM consults WHERE case_id=? AND target=? AND answered=''",
                               (c["id"], target)).fetchone():
                raise Refused(f"An {p['name']} ist schon eine Rückfrage offen.")
            if target in specs:
                n = self.db.execute("SELECT COUNT(*) FROM consults WHERE case_id=? AND specialist=1 "
                                    "AND kind='consult'", (c["id"],)).fetchone()[0]
                if n >= CONSULT_SPECIALISTS_MAX:
                    raise Refused(f"An diesem Vorgang gab es schon {n} Rückfragen an Spezialisten. "
                                  "Weitere Rückfragen gehen an Menschen des Bereichs.")
                if asker in specs and self._spec_to_spec_in_row(c["id"], specs) >= SPEC_TO_SPEC_IN_ROW:
                    raise Refused(f"{SPEC_TO_SPEC_IN_ROW} Antworten von Spezialisten in Folge; "
                                  "jetzt ist ein Mensch dran.")
            data.update({"to": target, "to_name": p["name"], "specialist": target in specs})
            self._entry(c["id"], asker, asker_name, "consult", text, data, internal=True)
            seq = self.db.execute("SELECT last_insert_rowid()").fetchone()[0]
            self.db.execute("INSERT INTO consults (seq, case_id, asked_by, asked_by_specialist, target, "
                            "target_name, specialist, at) VALUES (?,?,?,?,?,?,?,?)",
                            (seq, c["id"], asker, 1 if asker in specs else 0, target, p["name"],
                             1 if target in specs else 0, _now()))
            self.db.execute("INSERT OR IGNORE INTO involved VALUES (?,?,?,?)", (c["id"], target, "consulted", _now()))
            if "waiting_consult" in NEXT.get(r["status"], ()):
                self.db.execute("UPDATE cases SET status='waiting_consult' WHERE id=?", (c["id"],))
                self._entry(c["id"], asker, asker_name, "status", "",
                            {"from": r["status"], "to": "waiting_consult"}, internal=True)
        return seq

    def _spec_to_spec_in_row(self, cid, specs):
        """Beantwortete Rückfragen Spezialist → Spezialist seit dem letzten Eintrag eines Menschen."""
        last_human = 0
        for e in self.db.execute("SELECT seq, actor FROM entries WHERE case_id=? ORDER BY seq DESC", (cid,)):
            if e["actor"] not in specs and e["actor"] != "system":
                last_human = e["seq"]
                break
        return self.db.execute("SELECT COUNT(*) FROM consults WHERE case_id=? AND asked_by_specialist=1 "
                               "AND specialist=1 AND kind='consult' AND answered!='' AND answer_seq > ?",
                               (cid, last_human)).fetchone()[0]

    def answer_consult(self, c, uid, name, seq, text, data=None):
        """Die eine Antwort auf eine Rückfrage, intern. Nur die befragte Person, nur einmal.
        Sind danach keine Rückfragen mehr offen, ist der Vorgang wieder „in Arbeit“, und wer
        verantwortlich ist, ist wieder dran (§3.3)."""
        text = (text or "").strip()
        if not text:
            raise Refused("Eine leere Antwort wird nicht gespeichert.")
        if len(text) > BODY_MAX:
            text = text[:BODY_MAX - 1] + "…"
        data = {k: v for k, v in (data or {}).items() if k in ("run", "assistant") and isinstance(v, str)}
        with self.lock, self.db:
            k = self.db.execute("SELECT * FROM consults WHERE seq=? AND case_id=?", (seq, c["id"])).fetchone()
            if not k or k["target"] != uid:
                raise Refused("Diese Rückfrage ging nicht an dich.")
            if k["answered"]:
                raise Refused("Diese Rückfrage ist schon beantwortet.")
            r = self.db.execute("SELECT status FROM cases WHERE id=?", (c["id"],)).fetchone()
            if r["status"] in ENDED:
                raise Refused("Der Vorgang ist beendet.")
            data["consult"] = seq
            task = k["kind"] == "task"
            self._entry(c["id"], uid, name, "task_result" if task else "consult_answer", text, data, internal=True)
            aseq = self.db.execute("SELECT last_insert_rowid()").fetchone()[0]
            self.db.execute("UPDATE consults SET answer_seq=?, answered=? WHERE seq=?", (aseq, _now(), seq))
            still = self.db.execute("SELECT 1 FROM consults WHERE case_id=? AND answered=''", (c["id"],)).fetchone()
            if not still and r["status"] in ("waiting_consult", "waiting_task"):
                # der Status kehrt von selbst zurück -- die Befragten ändern ihn nie (§6)
                self.db.execute("UPDATE cases SET status='in_progress' WHERE id=?", (c["id"],))
                self._entry(c["id"], "system", "Automatisch", "status",
                            "Der Auftrag ist erledigt." if task else "Die Rückfragen sind beantwortet.",
                            {"from": r["status"], "to": "in_progress"}, internal=True)

    # --------------------------------------- Aufträge (0.22.0, RFC-0134 Stufe 2, §5)
    def taskable(self, c, lead):
        """Wem der Leiter einen Auftrag geben kann: die Spezialisten außer ihm selbst. Ob einer zu
        seinem Team gehört, weiß die App Spezialisten; hier gilt: nur Spezialisten, nie Menschen."""
        with self.lock:
            rows = self.db.execute("SELECT uid, name FROM people WHERE specialist=1 ORDER BY name").fetchall()
        return [{"uid": r["uid"], "name": r["name"]} for r in rows if r["uid"] not in (lead, c["reporter"])]

    def task(self, c, lead, lead_name, target, text, data=None, tasks_max=TASKS_MAX):
        """Ein Auftrag des Leiters (§5, D4): an einen Spezialisten, mit dessen ganzer Sicht, genau ein
        Ergebnis, nie verantwortlich. Nur wer verantwortlich und selbst Spezialist ist; einer zur Zeit;
        höchstens `tasks_max` je Vorgang. Tiefe eins ergibt sich: ein Beauftragter ist nie verantwortlich."""
        text = (text or "").strip()
        if not text:
            raise Refused("Ein Auftrag ohne Text wird nicht gespeichert.")
        if len(text) > BODY_MAX:
            raise Refused(f"Höchstens {BODY_MAX} Zeichen.")
        target = (target or "").strip()
        data = {k: v for k, v in (data or {}).items() if k in ("run", "assistant") and isinstance(v, str)}
        with self.lock, self.db:
            r = self.db.execute("SELECT responsible, spec_stop, status, reporter FROM cases WHERE id=?",
                                (c["id"],)).fetchone()
            if not r or r["status"] in ENDED:
                raise Refused("Der Vorgang ist beendet.")
            specs = {x["uid"] for x in self.db.execute("SELECT uid FROM people WHERE specialist=1")}
            if r["responsible"] != lead or lead not in specs:
                raise Refused("Aufträge gibt nur der Spezialist, der verantwortlich ist.")
            if r["spec_stop"]:
                raise Refused("An diesem Vorgang ist der Spezialist angehalten.")
            p = self.db.execute("SELECT name FROM people WHERE uid=?", (target,)).fetchone()
            if not p or target not in specs or target in (lead, r["reporter"]):
                raise Refused("Einen Auftrag bekommt nur ein anderer Spezialist.")
            if self.db.execute("SELECT 1 FROM consults WHERE case_id=? AND kind='task' AND answered=''",
                               (c["id"],)).fetchone():
                raise Refused("Ein Auftrag ist noch offen; der nächste geht erst nach seinem Ergebnis.")
            if self.db.execute("SELECT 1 FROM consults WHERE case_id=? AND target=? AND answered=''",
                               (c["id"], target)).fetchone():
                raise Refused(f"An {p['name']} ist schon eine Rückfrage offen.")
            n = self.db.execute("SELECT COUNT(*) FROM consults WHERE case_id=? AND kind='task'",
                                (c["id"],)).fetchone()[0]
            if n >= tasks_max:
                raise Refused(f"An diesem Vorgang gab es schon {n} Aufträge (Grenze {tasks_max}). "
                              "Jetzt abschließen, zur Prüfung markieren oder an die Menschen zurückgeben.")
            data.update({"to": target, "to_name": p["name"], "specialist": True, "n": n + 1})
            self._entry(c["id"], lead, lead_name, "task", text, data, internal=True)
            seq = self.db.execute("SELECT last_insert_rowid()").fetchone()[0]
            self.db.execute("INSERT INTO consults (seq, case_id, asked_by, asked_by_specialist, target, "
                            "target_name, specialist, at, kind) VALUES (?,?,?,?,?,?,?,?,?)",
                            (seq, c["id"], lead, 1, target, p["name"], 1, _now(), "task"))
            self.db.execute("INSERT OR IGNORE INTO involved VALUES (?,?,?,?)", (c["id"], target, "tasked", _now()))
            if "waiting_task" in NEXT.get(r["status"], ()):
                self.db.execute("UPDATE cases SET status='waiting_task' WHERE id=?", (c["id"],))
                self._entry(c["id"], lead, lead_name, "status", "",
                            {"from": r["status"], "to": "waiting_task"}, internal=True)
        return seq

    # ------------------------- Schließen durch den Leiter, Prüfung (0.23.0, RFC-0134 Stufe 3)
    def _mark(self, cid, code, text, actor, actor_name):
        """Unter der Sperre: ein Grund mehr für „zur Prüfung“ (intern vermerkt). Derselbe Grund
        zweimal zählt einmal. Jeder neue Grund lässt den prüfenden Spezialisten wieder ran."""
        r = self.db.execute("SELECT review_mark FROM cases WHERE id=?", (cid,)).fetchone()
        have = [x for x in (r["review_mark"] if r else "").split(",") if x]
        if code in have:
            return False
        have.append(code)
        self.db.execute("UPDATE cases SET review_mark=?, review_spec=0 WHERE id=?", (",".join(have), cid))
        self._entry(cid, actor, actor_name, "review_mark", _clip((text or "").strip(), 2000),
                    {"reason": code}, internal=True)
        return True

    def mark_review(self, c, actor, actor_name, text, by="person"):
        """§8: zur Prüfung markieren -- der Leiter mit seinem Werkzeug (`lead`: nur wer verantwortlich
        und Spezialist ist) oder ein Mensch des Bereichs (`person`, die Rechte prüft der Aufrufer).
        Immer mit Grund; auch an einem beendeten Vorgang."""
        text = (text or "").strip()
        if not text:
            raise Refused("Zur Prüfung markieren braucht einen Grund.")
        if len(text) > 2000:
            raise Refused("Der Grund: höchstens 2000 Zeichen.")
        with self.lock, self.db:
            if by == "lead":
                r = self.db.execute("SELECT responsible FROM cases WHERE id=?", (c["id"],)).fetchone()
                if not r or r["responsible"] != actor or not self.db.execute(
                        "SELECT 1 FROM people WHERE uid=? AND specialist=1", (actor,)).fetchone():
                    raise Refused("Als Leiter markiert nur der Spezialist, der verantwortlich ist.")
            if not self._mark(c["id"], "lead" if by == "lead" else "person", text, actor, actor_name):
                # derselbe Grund steht schon: der neue Text kommt als Vermerk dazu
                self._entry(c["id"], actor, actor_name, "review_mark", text,
                            {"reason": "lead" if by == "lead" else "person", "again": True}, internal=True)

    def close_by_lead(self, c, lead, lead_name, text, proof=0, no_write="", data=None, rand=random.random):
        """§7, D7: der Leiter schließt -- nur einen Vorgang, den ein anderes System durch ein Tor
        geliefert hat, und nur mit Beleg: dem ausgeführten, freigegebenen Aufruf in diesem Vorgang,
        oder der Begründung, warum nichts zu ändern war (dann geht er von selbst zur Prüfung).
        Der Schließtext ist öffentlich: ihn liest das andere System. Danach entscheidet die
        Stichprobe des Bereichs (D8 b), ob er zusätzlich zur Prüfung geht."""
        text = (text or "").strip()
        if not text:
            raise Refused("Schließen braucht einen Text: ihn liest das System, das den Vorgang geliefert hat.")
        if len(text) > BODY_MAX:
            raise Refused(f"Höchstens {BODY_MAX} Zeichen.")
        no_write = (no_write or "").strip()
        try:
            proof = int(proof or 0)
        except (TypeError, ValueError):
            raise Refused("Der Beleg ist die Nummer eines Eintrags in diesem Vorgang.")
        data = {k: v for k, v in (data or {}).items() if k in ("run", "assistant") and isinstance(v, str)}
        with self.lock, self.db:
            r = self.db.execute("SELECT responsible, spec_stop, status, object_kind, queue FROM cases WHERE id=?",
                                (c["id"],)).fetchone()
            if not r or r["status"] in ENDED:
                raise Refused("Der Vorgang ist beendet.")
            if r["responsible"] != lead or not self.db.execute(
                    "SELECT 1 FROM people WHERE uid=? AND specialist=1", (lead,)).fetchone():
                raise Refused("Schließen kann hier nur der Spezialist, der verantwortlich ist.")
            if r["spec_stop"]:
                raise Refused("An diesem Vorgang ist der Spezialist angehalten.")
            if r["object_kind"] != "gate":
                raise Refused("Schließen darf der Leiter nur Vorgänge, die ein anderes System durch ein Tor "
                              "geliefert hat. Diesen gib mit deiner Zusammenfassung an die Menschen zurück.")
            if self.db.execute("SELECT 1 FROM consults WHERE case_id=? AND answered=''", (c["id"],)).fetchone():
                raise Refused("Eine Rückfrage oder ein Auftrag ist noch offen.")
            if r["status"] == "waiting_approval":
                raise Refused("Ein Plan wartet noch auf die Freigabe eines Menschen.")
            if proof:
                e = self.db.execute("SELECT data FROM entries WHERE seq=? AND case_id=? AND type='spec'",
                                    (proof, c["id"])).fetchone()
                d = json.loads(e["data"] or "{}") if e else {}
                if d.get("kind") != "tool" or not (d.get("plan") or d.get("lifted_by")):
                    raise Refused(f"#{proof} belegt nichts: ein Beleg ist ein ausgeführter, freigegebener "
                                  "Aufruf in diesem Vorgang.")
                if d.get("failed"):
                    raise Refused(f"Der Aufruf #{proof} ist fehlgeschlagen; er belegt nichts.")
                if d.get("plan") and not self.db.execute(
                        "SELECT 1 FROM entries WHERE case_id=? AND type='approval' AND "
                        "json_extract(data, '$.plan')=? AND json_extract(data, '$.ok')=1 AND seq < ?",
                        (c["id"], d["plan"], proof)).fetchone():
                    raise Refused(f"Zum Aufruf #{proof} gibt es keine Freigabe eines Menschen.")
            elif not no_write:
                raise Refused("Ohne Beleg braucht das Schließen die Begründung, warum nichts zu ändern war.")
            if not self.db.execute("UPDATE cases SET status='closed', mark='closed_by_lead', ended=? "
                                   "WHERE id=? AND status=?", (_now(), c["id"], r["status"])).rowcount:
                raise Refused("Der Vorgang wurde inzwischen geändert.")
            self._entry(c["id"], lead, lead_name, "status", text,
                        {"from": r["status"], "to": "closed", "mark": "closed_by_lead", "proof": proof})
            self._entry(c["id"], lead, lead_name, "spec",
                        f"Abgeschlossen mit Beleg #{proof}." if proof
                        else f"Abgeschlossen ohne Änderung: {_clip(no_write, 2000)}",
                        dict(data, kind="end", reason="closed", proof=proof), internal=True)
            if not proof:
                self._mark(c["id"], "no_write", no_write, "system", "Automatisch")
            elif not self.db.execute("SELECT review_mark FROM cases WHERE id=?", (c["id"],)).fetchone()[0]:
                q = self.db.execute("SELECT review_share FROM queues WHERE id=?", (r["queue"],)).fetchone()
                share = q["review_share"] if q else REVIEW_SHARE
                if share and rand() * 100 < share:
                    self._mark(c["id"], "sample", f"Stichprobe ({share} % der vom Leiter geschlossenen Vorgänge "
                                                  "dieses Bereichs).", "system", "Automatisch")

    def reviewing(self, uid, c):
        """Ist uid der prüfende Spezialist dieses Vorgangs? Er liest ihn, solange das Merkmal steht."""
        if not uid or not c.get("review_mark"):
            return False
        with self.lock:
            q = self.db.execute("SELECT reviewer FROM queues WHERE id=?", (c["queue"],)).fetchone()
        return bool(q and q["reviewer"] == uid)

    def review(self, c, actor, actor_name, result, text, by_spec=False):
        """§8: die Prüfung -- „in Ordnung“ oder „Nacharbeit“, mit Text, ein Eintrag. Ein Mensch des
        Bereichs (die Rechte prüft der Aufrufer) oder der prüfende Spezialist des Bereichs (einmal je
        Markierung; `none` = kein Urteil, dann prüfen die Menschen). Niemand prüft seine eigene
        Arbeit. „Nacharbeit“ öffnet einen beendeten Vorgang wieder und weckt den Leiter."""
        text = (text or "").strip()
        if result not in REVIEW_RESULT and not (by_spec and result == "none"):
            raise Refused("Ergebnis: in Ordnung oder Nacharbeit.")
        if result != "ok" and not text:
            raise Refused("Nacharbeit braucht einen Text: was fehlt oder falsch ist.")
        if len(text) > BODY_MAX:
            raise Refused(f"Höchstens {BODY_MAX} Zeichen.")
        with self.lock, self.db:
            r = self.db.execute("SELECT review_mark, review_spec, status, responsible, queue FROM cases WHERE id=?",
                                (c["id"],)).fetchone()
            if not r or not r["review_mark"]:
                raise Refused("Dieser Vorgang ist nicht zur Prüfung markiert.")
            closer = self.db.execute("SELECT actor FROM entries WHERE case_id=? AND type='status' AND "
                                     "json_extract(data, '$.mark')='closed_by_lead' ORDER BY seq DESC LIMIT 1",
                                     (c["id"],)).fetchone()
            if actor in (r["responsible"], closer["actor"] if closer else None):
                raise Refused("Seine eigene Arbeit prüft niemand selbst.")
            if by_spec:
                q = self.db.execute("SELECT reviewer FROM queues WHERE id=?", (r["queue"],)).fetchone()
                if not q or q["reviewer"] != actor:
                    raise Refused("Prüfen kann hier nur der prüfende Spezialist des Bereichs.")
                if r["review_spec"]:
                    raise Refused("Zu dieser Markierung hat der prüfende Spezialist schon geliefert.")
            reasons = r["review_mark"]
            if result == "none":
                self.db.execute("UPDATE cases SET review_spec=1 WHERE id=?", (c["id"],))
                self._entry(c["id"], actor, actor_name, "review", text or "Kein Urteil.",
                            {"result": "none", "reasons": reasons}, internal=True)
                return
            self.db.execute("UPDATE cases SET review_mark='', review_spec=0 WHERE id=?", (c["id"],))
            self._entry(c["id"], actor, actor_name, "review", text,
                        {"result": result, "reasons": reasons}, internal=True)
            if result == "rework" and r["status"] in ENDED:
                self.db.execute("UPDATE cases SET status='reopened', mark='', ended='' WHERE id=?", (c["id"],))
                self._entry(c["id"], actor, actor_name, "status", "",
                            {"from": r["status"], "to": "reopened", "review": True}, internal=True)

    def set_spec_stop(self, c, on, actor, actor_name):
        """§5: ein Mensch hält den Spezialisten an diesem Vorgang an (oder lässt ihn wieder zu)."""
        with self.lock, self.db:
            self.db.execute("UPDATE cases SET spec_stop=? WHERE id=?", (1 if on else 0, c["id"]))
            self._entry(c["id"], actor, actor_name, "spec_stop", "", {"on": bool(on)}, internal=True)

    # ------------------------------------------ der Knoten (RFC-0069 Stufe 2)
    def open_by_object(self, kind, oid):
        """Der offene Vorgang zu einem Bezug, oder None. Damit ein Absender,
        der dieselbe Sache ein zweites Mal meldet (ein Wiederholungsversuch
        nach einem Fehler), keinen zweiten Vorgang anlegt."""
        with self.lock:
            r = self.db.execute(
                "SELECT number FROM cases WHERE object_kind=? AND object_id=? "
                "AND status NOT IN ('closed', 'rejected') ORDER BY created DESC LIMIT 1",
                (kind, oid)).fetchone()
        return self.get(r["number"]) if r else None

    def by_object(self, kind, oid, reporter):
        """0.21.0 (RFC-0135): der Vorgang zu einem Bezug DIESES Absenders, in
        jedem Status -- dieselbe `ref` zweimal ist eine Lieferung, auch wenn der
        erste Vorgang schon geschlossen ist."""
        with self.lock:
            r = self.db.execute(
                "SELECT number FROM cases WHERE object_kind=? AND object_id=? AND reporter=? "
                "ORDER BY created DESC LIMIT 1", (kind, oid, reporter)).fetchone()
        return self.get(r["number"]) if r else None

    def close_by_node(self, c, actor, actor_name, text):
        """Der Knoten schliesst seinen eigenen Vorgang -- mit dem Beweis
        (Neustart erfolgt) oder der Absage -- aus JEDEM offenen Status. Das
        ist keine Bearbeitung, die der Tabelle NEXT folgt, sondern ein
        Tatbestand: die Maschine ist neu gestartet, der Vorgang ist erledigt.
        Ein schon beendeter Vorgang bleibt, wie er ist (False)."""
        if c["status"] in ENDED:
            return False
        text = (text or "").strip()[:BODY_MAX]
        with self.lock, self.db:
            if not self.db.execute(
                    "UPDATE cases SET status='closed', ended=? WHERE id=? AND status=?",
                    (_now(), c["id"], c["status"])).rowcount:
                return False
            self._entry(c["id"], actor, actor_name, "status", text,
                        {"from": c["status"], "to": "closed", "by": "node"})
        return True

    def move(self, c, actor, actor_name, target, text=""):
        if target == c["queue"]:
            raise Refused("Der Vorgang liegt schon dort.")
        with self.lock, self.db:
            if not self.db.execute("SELECT 1 FROM queues WHERE id=?", (target,)).fetchone():
                raise Refused("Diesen Bereich gibt es nicht.")
            # 0.10.0 (D3): verschieben leert „verantwortlich“ -- der neue Bereich entscheidet
            if not self.db.execute("UPDATE cases SET queue=?, responsible='' WHERE id=? AND queue=?",
                                   (target, c["id"], c["queue"])).rowcount:
                raise Refused("Der Vorgang wurde inzwischen verschoben. Bitte neu laden.")
            # RFC-0061 §2.3: der alte Bereich bleibt Beobachter
            self.db.execute("INSERT OR IGNORE INTO observers VALUES (?,?)",
                            (c["id"], c["queue"]))
            self.db.execute("DELETE FROM observers WHERE case_id=? AND queue=?",
                            (c["id"], target))
            self._entry(c["id"], actor, actor_name, "move", (text or "").strip(),
                        {"from": c["queue"], "to": target,
                         **({"responsible_cleared": c["responsible"]} if c.get("responsible") else {})})
            self._first_responder(c["id"], target)

    def remove_person_data(self, months, now=None):
        """Q6: Personendaten eines Vorgangs, der seit `months` Monaten
        geschlossen oder abgelehnt ist, entfernen. Der Vorgang bleibt; die
        meldende Person wird zu „entfernt“ -- im Vorgang, in ihren eigenen
        Eintraegen und in den technischen Angaben (Benutzer-ID, Rollen,
        alles aus dem Browser). Was Bearbeitende geschrieben haben, bleibt.
        Gibt die Nummern zurueck."""
        now = now or time.time()
        cutoff = _months_before(now, months)
        done = []
        with self.lock, self.db:
            rows = self.db.execute(
                "SELECT id, number, reporter, tech FROM cases WHERE scrubbed = '' "
                f"AND status IN ({','.join('?' * len(ENDED))}) AND ended != '' AND ended <= ?",
                (*ENDED, cutoff)).fetchall()
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
            for r in rows:
                tech = json.loads(r["tech"] or "{}")
                att = dict(tech.get("attested") or {})
                att.pop("user_id", None)
                att.pop("roles", None)
                tech = {"attested": att}
                self.db.execute(
                    "UPDATE cases SET reporter=?, reporter_name=?, tech=?, scrubbed=? "
                    "WHERE id=?",
                    (REMOVED, REMOVED_NAME, json.dumps(tech, ensure_ascii=False),
                     stamp, r["id"]))
                self.db.execute("UPDATE entries SET actor=?, actor_name=? "
                                "WHERE case_id=? AND actor=?",
                                (REMOVED, REMOVED_NAME, r["id"], r["reporter"]))
                self._entry(r["id"], "system", "Löschfrist", "retention",
                            f"Personendaten der meldenden Person nach {months} "
                            f"Monaten entfernt.", {"months": months})
                done.append(r["number"])
        return done

    # ------------------------------------------------------------ Partner
    def partners(self, active_only=False):
        with self.lock:
            rows = [dict(r) for r in self.db.execute(
                "SELECT * FROM partners ORDER BY name")]
        return [r for r in rows if r["active"]] if active_only else rows

    def partner(self, pid):
        with self.lock:
            r = self.db.execute("SELECT * FROM partners WHERE id=?", (pid,)).fetchone()
        return dict(r) if r else None

    def partner_by_principal(self, principal):
        """Wer ruft an? Nur ein aktiver Partner, dessen Prinzipal genau
        dieser ist -- ein leerer Eintrag passt auf niemanden."""
        if not principal:
            return None
        with self.lock:
            r = self.db.execute("SELECT * FROM partners WHERE in_principal=? AND active=1",
                                (principal,)).fetchone()
        return dict(r) if r else None

    def save_partner(self, pid, name, url, out_key, in_principal, in_queue):
        pid = (pid or "").strip().lower()
        name = _clip((name or "").strip(), 80)
        url = (url or "").strip().rstrip("/")
        in_principal = (in_principal or "").strip()
        if not PARTNER_ID.fullmatch(pid):
            raise Refused("Kennung des Partners: Kleinbuchstaben, Ziffern, Bindestrich.")
        if not name:
            raise Refused("Ein Partner braucht einen Namen.")
        if url and not re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", url):
            raise Refused("Die Adresse des Partners ist eine http(s)-Adresse seiner "
                          "Vorgänge-App, z. B. https://vorgaenge.dev.example.org")
        with self.lock, self.db:
            if in_queue and not self.db.execute("SELECT 1 FROM queues WHERE id=?",
                                                (in_queue,)).fetchone():
                raise Refused("Diesen Bereich gibt es nicht.")
            if in_principal and self.db.execute(
                    "SELECT 1 FROM partners WHERE in_principal=? AND id!=?",
                    (in_principal, pid)).fetchone():
                raise Refused("Dieser Prinzipal gehört schon zu einem anderen Partner.")
            old = self.db.execute("SELECT * FROM partners WHERE id=?", (pid,)).fetchone()
            if old:
                # ein leeres Schluesselfeld heisst "behalten", nie "loeschen"
                self.db.execute(
                    "UPDATE partners SET name=?, url=?, out_key=?, in_principal=?, "
                    "in_queue=?, active=1 WHERE id=?",
                    (name, url, out_key or old["out_key"], in_principal,
                     in_queue or old["in_queue"], pid))
            else:
                self.db.execute(
                    "INSERT INTO partners (id, name, url, out_key, in_principal, "
                    "in_queue, active, created) VALUES (?,?,?,?,?,?,1,?)",
                    (pid, name, url, out_key or "", in_principal,
                     in_queue or DEFAULT_QUEUE, _now()))

    def deactivate_partner(self, pid):
        with self.lock, self.db:
            self.db.execute("UPDATE partners SET active=0 WHERE id=?", (pid,))

    # ------------------------------------------------------------ Uebergabe
    def handover_draft(self, c, partner, title, body, entry_seqs=(), with_tech=True,
                       handover_id=None, created=None, sender=""):
        """Das Dokument, wie es gehen wuerde (RFC-0061 §5.2). Deterministisch
        bei gleichen Eingaben -- Kennung und Zeit kommen aus der Vorschau
        mit, damit die Freigabe GENAU das schickt, was gezeigt wurde."""
        title = (title or "").strip()
        if not title:
            raise Refused("Die Übergabe braucht einen Betreff.")
        if len(title) > TITLE_MAX or len(body or "") > BODY_MAX:
            raise Refused("Betreff oder Text zu lang.")
        tech = {}
        att = (c.get("tech") or {}).get("attested") or {}
        if with_tech:
            for k in ("app", "version"):
                if att.get(k):
                    tech[k] = att[k]
            br = (c.get("tech") or {}).get("browser") or {}
            tech.update({k: br[k] for k in HANDOVER_BROWSER if br.get(k)})
        picked = {int(x) for x in entry_seqs or ()}
        entries = [{"at": e["at"], "type": e["type"], "text": e["text"]}
                   for e in c.get("entries") or ()
                   if e["seq"] in picked and e["type"] == "comment" and e["text"]]
        body = body or ""
        doc = {"handover_id": handover_id or str(uuid.uuid4()),
               "from": {"sender": sender, "case": c["number"]},
               "to": {"partner": partner["name"]},
               "kind": c["kind"], "title": title, "body": body,
               "object": ({"kind": c["object_kind"], "id": c["object_id"]}
                          if c.get("object_id") else None),
               "tech": tech, "entries": entries,
               "created": created or _now(),
               "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()}
        check_outgoing(doc)
        return doc

    def release(self, c, partner, doc, actor, actor_name):
        """Freigegeben: Status `handed_over`, Zuordnung zu Hause, Ausgang."""
        check_outgoing(doc)
        if not partner.get("active") or not partner.get("url") or not partner.get("out_key"):
            raise Refused("Dieser Partner ist nicht zum Senden eingerichtet "
                          "(Adresse und Schlüssel fehlen).")
        if "handed_over" not in NEXT.get(c["status"], ()):
            raise Refused(f"Aus „{STATUS_LABEL.get(c['status'])}“ wird nicht übergeben.")
        raw = canonical(doc)
        with self.lock, self.db:
            if not self.db.execute("UPDATE cases SET status='handed_over', ended='' "
                                   "WHERE id=? AND status=?",
                                   (c["id"], c["status"])).rowcount:
                raise Refused("Der Vorgang wurde inzwischen geändert. Bitte neu laden.")
            self.db.execute("INSERT INTO handovers VALUES (?,?,?,?,?,?,?)",
                            (doc["handover_id"], "out", c["id"], partner["id"], raw,
                             hashlib.sha256(raw.encode()).hexdigest(), _now()))
            self.db.execute("INSERT INTO outbox (partner_id, handover_id, doc, created) "
                            "VALUES (?,?,?,?)", (partner["id"], doc["handover_id"], raw, _now()))
            self._entry(c["id"], actor, actor_name, "handover",
                        f"Übergeben an {partner['name']}.",
                        {"from": c["status"], "to": "handed_over",
                         "partner": partner["id"], "handover_id": doc["handover_id"],
                         "doc": doc})
        return doc["handover_id"]

    def receive(self, partner, raw_bytes):
        """Ein Dokument eines Partners. Unveraendert gespeichert, mit Hash;
        der Vorgang hier wird daraus abgeleitet, nie umgekehrt (§10.5).
        Doppelte Zustellung: dieselbe Antwort, nichts doppelt. Gibt
        (status, number) zurueck."""
        try:
            doc = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise Refused("Kein JSON.")
        if not isinstance(doc, dict):
            raise Refused("JSON-Objekt erwartet.")
        hid = str(doc.get("handover_id") or "")
        if not re.fullmatch(r"[0-9a-f-]{36}", hid):
            raise Refused("handover_id fehlt oder ist keine UUID.")
        body = doc.get("body") or ""
        if not isinstance(body, str) or hashlib.sha256(body.encode("utf-8")).hexdigest() \
                != doc.get("body_sha256"):
            raise Refused("body_sha256 passt nicht zum Text.")
        raw = raw_bytes.decode("utf-8")
        sha = hashlib.sha256(raw_bytes).hexdigest()
        with self.lock, self.db:
            seen = self.db.execute("SELECT case_id, partner_id FROM handovers "
                                   "WHERE handover_id=? AND direction='in'", (hid,)).fetchone()
            if seen:
                if seen["partner_id"] != partner["id"]:
                    raise Refused("Diese Kennung gehört einem anderen Partner.")
                num = self.db.execute("SELECT number FROM cases WHERE id=?",
                                      (seen["case_id"],)).fetchone()
                return "duplicate", num["number"] if num else ""
            if doc.get("answer_to"):
                # eine Antwort auf UNSERE Uebergabe -- nur von dem Partner,
                # an den sie ging
                home = self.db.execute(
                    "SELECT case_id FROM handovers WHERE handover_id=? AND direction='out' "
                    "AND partner_id=?", (str(doc["answer_to"]), partner["id"])).fetchone()
                if not home:
                    raise Refused("Auf diese Übergabe kann dieser Partner nicht antworten.")
                c = self.db.execute("SELECT * FROM cases WHERE id=?",
                                    (home["case_id"],)).fetchone()
                self.db.execute("INSERT INTO handovers VALUES (?,?,?,?,?,?,?)",
                                (hid, "in", c["id"], partner["id"], raw, sha, _now()))
                self._entry(c["id"], f"partner:{partner['id']}", partner["name"], "answer",
                            _clip(body, BODY_MAX), {"handover_id": hid,
                                                    "answer_to": doc["answer_to"]})
                if c["status"] == "handed_over":
                    self.db.execute("UPDATE cases SET status='answered' WHERE id=?", (c["id"],))
                    self._entry(c["id"], "system", "Übergabe", "status", "",
                                {"from": "handed_over", "to": "answered"})
                return "answer", c["number"]
            kind = doc.get("kind") if doc.get("kind") in KINDS else "bug"
            title = _clip((doc.get("title") or "").strip() or "(ohne Betreff)", TITLE_MAX)
            obj = doc.get("object") if isinstance(doc.get("object"), dict) else {}
            queue = partner.get("in_queue") or DEFAULT_QUEUE
            if not self.db.execute("SELECT 1 FROM queues WHERE id=?", (queue,)).fetchone():
                queue = DEFAULT_QUEUE
            cid = str(uuid.uuid4())
            number = self._number()
            tech = {"handover": {"partner": partner["id"], "from": doc.get("from"),
                                 "sha256": sha},
                    "received": {k: v for k, v in (doc.get("tech") or {}).items()
                                 if isinstance(v, (str, int, float))}}
            at = _now()
            self.db.execute(
                "INSERT INTO cases (id, number, kind, title, body, status, queue, "
                "reporter, reporter_name, object_kind, object_id, source_instance, "
                "source_app, tech, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (cid, number, kind, title, _clip(body, BODY_MAX), "new", queue,
                 f"partner:{partner['id']}", partner["name"],
                 _clip(obj.get("kind"), 40), _clip(obj.get("id"), 200),
                 "", "", json.dumps(tech, ensure_ascii=False), at, at))
            self.db.execute("INSERT INTO handovers VALUES (?,?,?,?,?,?,?)",
                            (hid, "in", cid, partner["id"], raw, sha, at))
            self._entry(cid, f"partner:{partner['id']}", partner["name"], "received",
                        "", {"queue": queue, "handover_id": hid})
            for e in doc.get("entries") or ():
                if isinstance(e, dict) and e.get("text"):
                    self._entry(cid, f"partner:{partner['id']}", partner["name"],
                                "comment", _clip(e["text"], BODY_MAX),
                                {"original_at": _clip(e.get("at"), 30)})
            return "created", number

    def received_from(self, c):
        """(handover_id, partner) wenn dieser Vorgang aus einer Uebergabe
        stammt, sonst None."""
        with self.lock:
            r = self.db.execute("SELECT handover_id, partner_id FROM handovers "
                                "WHERE case_id=? AND direction='in' ORDER BY created LIMIT 1",
                                (c["id"],)).fetchone()
        if not r or c["reporter"] != f"partner:{r['partner_id']}":
            return None
        return r["handover_id"], self.partner(r["partner_id"])

    def answer(self, c, actor, actor_name, text):
        """Antwort an den Partner, von dem dieser Vorgang kam (§5.3) --
        auch sie verlaesst den Mandanten, also nur auf ausdruecklichen Klick."""
        got = self.received_from(c)
        if not got or not got[1]:
            raise Refused("Dieser Vorgang kam nicht aus einer Übergabe.")
        hid, partner = got
        text = (text or "").strip()
        if not text:
            raise Refused("Eine leere Antwort wird nicht gesendet.")
        if len(text) > BODY_MAX:
            raise Refused(f"Höchstens {BODY_MAX} Zeichen.")
        doc = {"handover_id": str(uuid.uuid4()), "answer_to": hid, "body": text,
               "created": _now(),
               "body_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
        check_outgoing(doc)
        raw = canonical(doc)
        with self.lock, self.db:
            self.db.execute("INSERT INTO handovers VALUES (?,?,?,?,?,?,?)",
                            (doc["handover_id"], "out", c["id"], partner["id"], raw,
                             hashlib.sha256(raw.encode()).hexdigest(), _now()))
            self.db.execute("INSERT INTO outbox (partner_id, handover_id, doc, created) "
                            "VALUES (?,?,?,?)", (partner["id"], doc["handover_id"], raw, _now()))
            self._entry(c["id"], actor, actor_name, "answer_sent", text,
                        {"partner": partner["id"], "handover_id": doc["handover_id"]})
        return doc["handover_id"]

    # ------------------------------------------------------------ Ausgang
    def outbox_due(self, now=None):
        now = now or time.time()
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT * FROM outbox WHERE acked='' AND next_try<=? ORDER BY seq", (now,))]

    def outbox_for_case(self, cid):
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT o.* FROM outbox o JOIN handovers h ON h.handover_id=o.handover_id "
                "WHERE h.case_id=? AND h.direction='out' ORDER BY o.seq", (cid,))]

    def outbox_result(self, seq, ok, error="", now=None):
        now = now or time.time()
        with self.lock, self.db:
            if ok:
                self.db.execute("UPDATE outbox SET acked=?, last_error='', "
                                "attempts=attempts+1 WHERE seq=?", (_now(), seq))
            else:
                n = self.db.execute("SELECT attempts FROM outbox WHERE seq=?",
                                    (seq,)).fetchone()["attempts"] + 1
                # 30 s, 1, 2, 4 ... Minuten, hoechstens eine Stunde
                self.db.execute("UPDATE outbox SET attempts=?, next_try=?, last_error=? "
                                "WHERE seq=?",
                                (n, now + min(3600, 30 * 2 ** (n - 1)), _clip(error, 300), seq))

    def submissions_by(self, instance, seconds):
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM cases WHERE source_instance=? "
                                   "AND created>=? AND tech LIKE '%\"submitted_by\"%'",
                                   (instance, since)).fetchone()[0]

    def recent_by(self, reporter, seconds):
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM cases WHERE reporter=? "
                                   "AND created>=?", (reporter, since)).fetchone()[0]


    # ------------------------------------------- Prozesse (0.26.0, RFC-0152 Stufe 1)
    # Die Regeln stehen hier, das Lesen des Modells in prozess.py. Ein Schritt wird
    # nur am Schritt abgeschlossen, an dem der Vorgang JETZT steht (gelesen in der
    # Sperre) -- zwei, die gleichzeitig abschließen, bekommen einmal „inzwischen weiter“.
    def publish_process(self, key, xml, actor, actor_name):
        """Ein Modell prüfen und als nächste Version der Kennung einfrieren (D10).
        -> {"key", "version", "name", "same"}; Refused mit allen Gründen."""
        try:
            model = prozess.parse(xml)
        except prozess.ModelError as e:
            raise Refused("Das Modell passt nicht zur Teilmenge: " + "; ".join(e.reasons[:25]))
        key = (key or "").strip() or prozess.key_from(model)
        if not prozess.KEY.match(key):
            raise Refused("Kennung: Kleinbuchstaben, Ziffern, Bindestrich, mit Buchstabe vorn, "
                          "höchstens 40 Zeichen.")
        sha = hashlib.sha256(xml).hexdigest()
        with self.lock, self.db:
            last = self.db.execute("SELECT version, sha256 FROM processes WHERE key=? "
                                   "ORDER BY version DESC LIMIT 1", (key,)).fetchone()
            if last and last["sha256"] == sha:
                return {"key": key, "version": last["version"], "name": model["name"], "same": True}
            version = (last["version"] if last else 0) + 1
            self.db.execute("INSERT INTO processes VALUES (?,?,?,?,?,?,?,?,?)",
                            (key, version, model["name"], bytes(xml), json.dumps(model, ensure_ascii=False),
                             sha, _now(), actor, _clip(actor_name, 120)))
            self._plan_start(key, version, model, time.time())
        return {"key": key, "version": version, "name": model["name"], "same": False}

    def processes(self):
        """Je Kennung die neueste Version, die Zahl der Versionen und der offenen Vorgänge."""
        with self.lock:
            rows = [dict(r) for r in self.db.execute(
                "SELECT p.key, p.version, p.name, p.published, p.published_by_name, "
                "(SELECT COUNT(*) FROM processes q WHERE q.key=p.key) AS versions FROM processes p "
                "WHERE p.version=(SELECT MAX(version) FROM processes q WHERE q.key=p.key) ORDER BY p.name")]
            for r in rows:
                r["open"] = self.db.execute(
                    "SELECT COUNT(*) FROM cases WHERE json_extract(tech, '$.process.key')=? "
                    "AND status NOT IN ('closed', 'rejected')", (r["key"],)).fetchone()[0]
        # 0.32.0 (V23): the name comes from the BPMN model and is not unique -- two
        # keys with the same name looked like one process listed twice. `label` is
        # what a selection shows; the key is added only where names collide.
        names = {}
        for r in rows:
            names[r["name"].strip().casefold()] = names.get(r["name"].strip().casefold(), 0) + 1
        for r in rows:
            r["same_name"] = names[r["name"].strip().casefold()] > 1
            r["label"] = (f"{r['name']} ({r['key']}, Version {r['version']})" if r["same_name"]
                          else f"{r['name']} (Version {r['version']})")
        return rows

    def same_name_keys(self, key, name):
        """0.32.0 (V23): other process keys whose newest version carries this name."""
        n = (name or "").strip().casefold()
        return [r["key"] for r in self.processes()
                if r["key"] != key and r["name"].strip().casefold() == n]

    START_GRACE_DAYS = 30

    def public_forms(self):
        """Stufe 3 (§8): je Kennung die neueste Version mit öffentlichem Startformular,
        nur die Feldliste -- für die Tür, die `webbau` beim Veröffentlichen fragt."""
        out = []
        for r in self.processes():
            pm = self.process(r["key"])
            fields = prozess.start_form(pm["model"]) if pm else None
            if fields:
                out.append({"key": pm["key"], "version": pm["version"], "name": pm["name"],
                            "fields": fields})
        return out

    def start_version(self, key, version):
        """D9: die Version, gegen die ein Startformular abgeschickt wurde. Die neueste
        immer; eine ältere noch 30 Tage, nachdem die nächste veröffentlicht wurde (die
        Seite ist vielleicht noch nicht neu veröffentlicht). -> Version oder Refused."""
        try:
            version = int(version)
        except (TypeError, ValueError):
            raise Refused("version: eine Zahl.")
        with self.lock:
            rows = self.db.execute("SELECT version, published FROM processes WHERE key=? ORDER BY version",
                                   (key,)).fetchall()
        known = [r["version"] for r in rows]
        if version not in known:
            raise Refused("Diese Version des Prozesses gibt es nicht.")
        if version == known[-1]:
            return version
        nxt = next(r["published"] for r in rows if r["version"] > version)
        try:
            since = calendar.timegm(time.strptime(nxt[:19], "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            raise Refused("Diese Version des Formulars ist veraltet.")
        if time.time() - since > self.START_GRACE_DAYS * 86400:
            raise Refused("Diese Version des Formulars ist veraltet (seit mehr als "
                          f"{self.START_GRACE_DAYS} Tagen gibt es eine neuere).")
        return version

    def process_versions(self, key):
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT key, version, name, sha256, published, published_by_name FROM processes "
                "WHERE key=? ORDER BY version DESC", (key,))]

    def process(self, key, version=None, xml=False):
        """Eine Version (ohne Angabe die neueste) mit dem gelesenen Modell."""
        with self.lock:
            if version is None:
                r = self.db.execute("SELECT * FROM processes WHERE key=? ORDER BY version DESC LIMIT 1",
                                    (key,)).fetchone()
            else:
                r = self.db.execute("SELECT * FROM processes WHERE key=? AND version=?",
                                    (key, int(version))).fetchone()
        if not r:
            return None
        out = {k: r[k] for k in ("key", "version", "name", "published", "published_by_name", "sha256")}
        out["model"] = json.loads(r["model"])
        if xml:
            out["xml"] = bytes(r["xml"])
        return out

    def process_steps(self, key, version):
        """Offene Vorgänge je Schritt (0.30.0: je aktivem Schritt, ein Vorgang an zwei
        Schritten zählt an beiden)."""
        return {sid: len(v["cases"]) for sid, v in self.process_view(key, version)["steps"].items()}

    def process_view(self, key, version, now=None):
        """Die Prozessansicht (§9) einer Version: je Schritt die offenen Vorgänge, wie viele
        davon überfällig sind und wie viele auf einen Halter warten; dazu die Vorgänge mit
        Wiedervorlage bis heute. -> {"steps": {Schritt: {"cases", "late", "unheld"}},
        "resubmit": [...], "open": n}; ein Vorgang ist {number, title, queue, since, due}."""
        today = _iso(now or time.time())[:10]
        iso = _iso(now or time.time())
        with self.lock:
            rows = [dict(r) for r in self.db.execute(
                "SELECT number, title, queue, status, reporter, responsible, assignee, resubmit, tech FROM cases "
                "WHERE json_extract(tech, '$.process.key')=? AND json_extract(tech, '$.process.version')=? "
                "AND status NOT IN ('closed', 'rejected') ORDER BY created", (key, int(version)))]
        out = {"steps": {}, "resubmit": [], "open": len(rows)}
        for r in rows:
            st = json.loads(r.pop("tech") or "{}").get("process") or {}
            base = {k: r[k] for k in ("number", "title", "queue", "status", "reporter", "responsible", "assignee")}
            if r["resubmit"] and r["resubmit"] <= today:
                out["resubmit"].append(dict(base, resubmit=r["resubmit"]))
            for sid, a in prozess.active_of(st).items():
                v = out["steps"].setdefault(sid, {"cases": [], "late": 0, "unheld": 0})
                late = bool(a.get("due") and a["due"] <= iso)
                unheld = (a.get("assign") or {}).get("via") == "none"
                v["late"] += late
                v["unheld"] += unheld
                v["cases"].append(dict(base, since=a.get("since", ""), due=a.get("due") or a.get("until", ""), late=late,
                                       unheld=unheld))
        return out

    def _case_process(self, c, step):
        """In der Sperre: Stand, Kontext und Modell des Vorgangs, wie sie JETZT sind."""
        r = self.db.execute("SELECT status, tech FROM cases WHERE id=?", (c["id"],)).fetchone()
        tech = json.loads(r["tech"] or "{}")
        st = tech.get("process")
        if not st:
            raise Refused("Dieser Vorgang hat keinen Prozess.")
        if r["status"] in ENDED or st.get("done"):
            raise Refused("Der Prozess dieses Vorgangs ist beendet.")
        # 0.30.0 (Stufe 4): ein Vorgang kann an mehreren Schritten zugleich stehen
        if step is not None and step not in prozess.active_of(st):
            raise Refused("Der Vorgang ist inzwischen weiter. Bitte neu laden.")
        p = self.db.execute("SELECT model FROM processes WHERE key=? AND version=?",
                            (st["key"], st["version"])).fetchone()
        if not p:
            raise Refused("Die Version des Prozesses fehlt in der Ablage.")
        return r["status"], tech, st, tech.get("context") or {}, json.loads(p["model"])

    def _save(self, cid, tech, st, ctx):
        tech["process"], tech["context"] = st, ctx
        self.db.execute("UPDATE cases SET tech=? WHERE id=?", (json.dumps(tech, ensure_ascii=False), cid))

    def _go(self, cid, status, model, st, ctx, from_step, option, actor, actor_name, tech=None, now=None):
        """Vom Schritt `from_step` weiter (bei einer Entscheidung mit `option`). 0.30.0 (Stufe 4):
        ein Schritt kann mehrere Wege öffnen (paralleles Gateway); `from_step` hört auf zu
        warten, die übrigen aktiven Schritte bleiben."""
        act = prozess.active_of(st)
        if model["steps"][from_step]["kind"] == "start":
            todo = [(None, from_step)]
        else:
            act.pop(from_step, None)
            try:
                todo = [(f, model["flows"][f]["to"]) for f in prozess.out_flows(model, from_step, option)]
            except ValueError as e:
                raise Refused(str(e))
        return self._run(cid, status, model, st, ctx, todo, tech, now)

    def _run(self, cid, status, model, st, ctx, todo, tech=None, now=None):
        """In der Sperre: die Wege `todo` laufen lassen (prozess.walk), jede Regel-Entscheidung,
        jede Zusammenführung und jeder neue Schritt ein Eintrag; sind keine Schritte mehr aktiv,
        endet der Prozess und schließt den Vorgang. -> der erste aktive Schritt (oder das Ende)."""
        now = now or time.time()
        act = prozess.active_of(st)
        joins = st.setdefault("joins", {})
        try:
            w = prozess.walk(model, ctx, todo, joins)
        except ValueError as e:
            raise Refused(str(e))
        if tech is None:
            tech = json.loads(self.db.execute("SELECT tech FROM cases WHERE id=?", (cid,)).fetchone()["tech"])
        for sid, opt in w["auto"]:
            self._entry(cid, "system", "Regel", "decision",
                        f"{model['steps'][sid].get('question') or sid}: {opt}",
                        {"step": sid, "option": opt, "by": "rule", "rule": model["steps"][sid].get("rule")},
                        internal=True)
            self._process_event(cid, st, "decisiontaken", sid, model, {"option": opt, "by": "rule"})
        for sid in w["joined"]:
            self._entry(cid, "system", "Prozess", "step", f"Wege zusammengeführt: {prozess.step_label(model, sid)}",
                        {"step": sid, "event": "joined"}, internal=True)
        for sid in w["held"]:
            self._entry(cid, "system", "Prozess", "step",
                        f"{prozess.step_label(model, sid)}: ein Weg ist angekommen, die anderen fehlen noch",
                        {"step": sid, "event": "held", "arrived": joins.get(sid, [])}, internal=True)
        started = []
        for sid in w["wait"]:
            if sid in act:
                continue          # zwei Wege an derselben Aufgabe: sie wartet einmal
            s = model["steps"][sid]
            a = {"since": _iso(now)}
            res = self._assign(cid, model, s, ctx)
            if res:
                a["assign"] = res
            if s["kind"] == "task" and s.get("deadline"):
                a["due"] = _iso(now + prozess.seconds(s["deadline"]))
            if s["kind"] == "wait" and s.get("timer"):
                a["until"] = _iso(now + prozess.seconds(s["timer"]))
            if s["kind"] == "service":
                # 0.31.0 (§6.5): der Takt ruft den Dienst, außerhalb der Sperre
                a["service"] = {"tries": 0, "next": _iso(now)}
            if s["kind"] == "call":
                # 0.31.0 (§7): die id des Kinds steht VOR seinem Anlegen im Eltern-Vorgang
                a["child"] = str(uuid.uuid4())
            timers = {b: _iso(now + prozess.seconds(bs["timer"])) for b, bs in model["steps"].items()
                      if bs["kind"] == "boundary" and bs.get("on") == sid and bs.get("timer")}
            if timers:
                a["timers"] = timers
            act[sid] = a
            started.append(sid)
        for sid in w["ends"]:
            if act:
                self._entry(cid, "system", "Prozess", "step", f"Weg beendet: {prozess.step_label(model, sid)}",
                            {"step": sid, "event": "branch_ended"}, internal=True)
        if not act:
            end = (w["ends"] or [st.get("at") or ""])[-1]
            st["at"], st["since"], st["done"] = end, _iso(now), _iso(now)
            st.pop("assign", None)
            if joins:
                self._entry(cid, "system", "Prozess", "step",
                            "Beendet, obwohl eine Zusammenführung noch auf Wege wartete: "
                            + ", ".join(prozess.step_label(model, j) for j in joins), {"event": "joins_open",
                                                                                      "joins": dict(joins)},
                            internal=True)
                joins.clear()
            self._save(cid, tech, st, ctx)
            name = prozess.step_label(model, end)
            self._entry(cid, "system", "Prozess", "step", f"Prozess beendet: {name}",
                        {"step": end, "event": "ended"}, internal=True)
            self._process_event(cid, st, "processended", end, model)
            if status not in ENDED and self.db.execute(
                    "UPDATE cases SET status='closed', ended=? WHERE id=? AND status=?",
                    (_now(), cid, status)).rowcount:
                self._entry(cid, "system", "Prozess", "status", f"Der Prozess ist am Ende „{name}“.",
                            {"from": status, "to": "closed", "by": "process"})
            return end
        self._mirror(st)
        self._save(cid, tech, st, ctx)
        for sid in started:
            s, a = model["steps"][sid], act[sid]
            res = a.get("assign")
            word = "wartet auf die Leitung" if s["kind"] == "decision" else (
                f"Rolle {res['path'] if res else s.get('role') or '–'}" if s["kind"] == "task"
                else f"wartet {s.get('timer', '')}" if s["kind"] == "wait"
                else f"Dienst {s.get('destination', '')}{s.get('path', '')}" if s["kind"] == "service"
                else f"Kind-Vorgang im Bereich {s.get('queue') or 'des Vorgangs'}" if s["kind"] == "call"
                else prozess.KIND_WORD.get(s["kind"], ""))
            self._entry(cid, "system", "Prozess", "step", f"{s['name']} ({word})",
                        {"step": sid, "event": "started",
                         **({"due": a["due"]} if a.get("due") else {}),
                         **({"until": a["until"]} if a.get("until") else {}),
                         **({"assign": {k: res[k] for k in ("role", "unit", "via", "at")}} if res else {})},
                        internal=True)
            self._process_event(cid, st, "stepstarted", sid, model)
            if res and res.get("via") == "none":
                self._process_event(cid, st, "roleunresolved", sid, model, {"role": res.get("role", "")})
        for sid in started:
            if model["steps"][sid]["kind"] == "call":
                self._call(cid, model, model["steps"][sid], ctx, act[sid]["child"])
        return st["at"]

    @staticmethod
    def _mirror(st):
        """`at`, `since` und `assign` nennen den ersten aktiven Schritt -- so lesen Seiten,
        Tests und die Tür aus 0.26–0.29 weiter einen Schritt."""
        act = st.get("active") or {}
        if not act:
            return
        at = next(iter(act))
        st["at"], st["since"] = at, act[at].get("since", "")
        if act[at].get("assign"):
            st["assign"] = act[at]["assign"]
        else:
            st.pop("assign", None)

    # Ereignisse des Prozesses (§9, RFC-0127): an den ganzen Mandanten, dünn
    PROCESS_EVENTS = ("stepstarted", "stepcompleted", "decisiontaken", "roleunresolved", "stepoverdue",
                      "processended", "stepfailed")

    def _process_event(self, cid, st, kind, step, model, extra=None):
        if not self.events or kind not in self.PROCESS_EVENTS:
            return
        c = self.db.execute("SELECT number FROM cases WHERE id=?", (cid,)).fetchone()
        if not c:
            return
        data = {"case": c["number"], "process": st.get("key", ""), "version": int(st.get("version") or 0),
                "step": step, "name": prozess.step_label(model, step)[:120]}
        for k, v in (extra or {}).items():
            data[k] = _clip(v, 80)
        doc = {"type": f"app.vorgaenge.process.{kind}.v1", "subject": c["number"], "data": data}
        self.db.execute("INSERT INTO event_outbox (case_id, addressee, doc, created) VALUES (?,?,?,?)",
                        (cid, "", json.dumps(doc, ensure_ascii=False), _now()))

    # ------------------------------------------- Rollen nach Einheit (0.28.0, Stufe 2)
    def _assign(self, cid, model, s, ctx):
        """In der Sperre: die Rolle einer Aufgabe nach Einheit auflösen (§5). Nur für eine
        Aufgabe mit Rolle UND `oaap:unitField`; sonst None (Stufe 1: der Bereich). Die
        Halter lesen den Vorgang: ein Bereich als Beobachter, eine Person als Beteiligte."""
        if not (self.org and s.get("kind") == "task" and s.get("role") and s.get("unit_field")):
            return None
        units, err = self.org.try_units()
        q = self.db.execute("SELECT c.queue, COALESCE(q.title, c.queue) AS title FROM cases c "
                            "LEFT JOIN queues q ON q.id = c.queue WHERE c.id=?", (cid,)).fetchone()
        people = self.db.execute("SELECT COUNT(*) FROM queue_members WHERE queue=?",
                                 (q["queue"],)).fetchone()[0]
        holders = self._holders_of(s["role"])
        fd = prozess.field(model, s["unit_field"]) or {}
        res = einheiten.resolve(s["role"], str(ctx.get(s["unit_field"]) or "").strip(), units, holders,
                                q["queue"], q["title"], people, fd.get("label", ""), err)
        if res["via"] == "unit":
            for h in res["holders"]:
                if h["kind"] == "queue" and h["ref"] != q["queue"]:
                    self.db.execute("INSERT OR IGNORE INTO observers VALUES (?,?)", (cid, h["ref"]))
                elif h["kind"] == "person":
                    self.db.execute("INSERT OR IGNORE INTO involved VALUES (?,?,?,?)",
                                    (cid, h["ref"], "holder", _now()))
        return res

    def _holders_of(self, role=None):
        sql = ("SELECT h.unit, h.role, h.kind, h.ref, h.by, h.at, "
               "CASE h.kind WHEN 'person' THEN COALESCE(p.name, h.ref) ELSE COALESCE(q.title, h.ref) END AS name "
               "FROM role_holders h LEFT JOIN people p ON h.kind='person' AND p.uid=h.ref "
               "LEFT JOIN queues q ON h.kind='queue' AND q.id=h.ref")
        args = ()
        if role is not None:
            sql, args = sql + " WHERE h.role=?", (role,)
        return [dict(r) for r in self.db.execute(sql + " ORDER BY h.role, name", args)]

    def holders(self):
        with self.lock:
            return self._holders_of()

    def add_holder(self, unit, role, kind, ref, actor):
        role = (role or "").strip()
        if not prozess.ROLE.match(role):
            raise Refused("Rolle: Buchstaben, Ziffern, Bindestrich, Punkt oder Unterstrich, höchstens 80 Zeichen.")
        if kind not in ("person", "queue"):
            raise Refused("Halter ist eine Person oder ein Bereich.")
        if not unit:
            raise Refused("Bitte eine Einheit wählen.")
        with self.lock, self.db:
            table, col = ("people", "uid") if kind == "person" else ("queues", "id")
            if not self.db.execute(f"SELECT 1 FROM {table} WHERE {col}=?", (ref,)).fetchone():
                raise Refused("Diese Person hat die App noch nie geöffnet." if kind == "person"
                              else "Diesen Bereich gibt es nicht.")
            self.db.execute("INSERT OR IGNORE INTO role_holders VALUES (?,?,?,?,?,?)",
                            (unit, role, kind, ref, actor, _now()))

    def remove_holder(self, unit, role, kind, ref):
        with self.lock, self.db:
            self.db.execute("DELETE FROM role_holders WHERE unit=? AND role=? AND kind=? AND ref=?",
                            (unit, role, kind, ref))

    def step_reassign(self, c, actor, actor_name, step=None):
        """Die Leitung lässt die Rolle eines jetzigen Schritts neu auflösen -- nach einer
        Änderung der Halter oder der Einheiten. Ein Eintrag mit dem neuen Pfad.
        0.30.0: bei mehreren aktiven Schritten der genannte (ohne: der erste)."""
        with self.lock, self.db:
            _, tech, st, ctx, model = self._case_process(c, step or None)
            act = prozess.active_of(st)
            s = model["steps"].get(step or st.get("at")) or {}
            res = self._assign(c["id"], model, s, ctx)
            if not res:
                raise Refused("Dieser Schritt hat keine Rolle nach Einheit.")
            act[s["id"]]["assign"] = res
            self._mirror(st)
            self._save(c["id"], tech, st, ctx)
            self._entry(c["id"], actor, actor_name, "step", f"{s['name']} neu zugeordnet: {res['path']}",
                        {"step": s["id"], "event": "assigned",
                         "assign": {k: res[k] for k in ("role", "unit", "via", "at")}}, internal=True)
            return res

    def _working(self, cid, status, actor, actor_name):
        """Wer einen Schritt abschließt oder entscheidet, arbeitet: neu/Klärung -> in Arbeit."""
        if status in ("new", "triage") and self.db.execute(
                "UPDATE cases SET status='in_progress' WHERE id=? AND status=?", (cid, status)).rowcount:
            self._entry(cid, actor, actor_name, "status", "", {"from": status, "to": "in_progress", "by": "process"})
            return "in_progress"
        return status

    def _write_context(self, cid, ctx, values, step, actor, actor_name, reason=""):
        """Jede Änderung ein Eintrag mit alt und neu (§4)."""
        changes = {k: [ctx.get(k, ""), v] for k, v in values.items() if ctx.get(k) != v}
        if not changes:
            return False
        ctx.update(values)
        self._entry(cid, actor, actor_name, "context", reason,
                    {"step": step, "changes": changes}, internal=True)
        return True

    def _codes(self):
        """Die Kürzel der Einheiten für die Prüfung eines Felds vom Typ unit -- None, wenn
        es keine Einheiten gibt oder sie gerade nicht lesbar sind (dann Text wie Stufe 1)."""
        return self.org.codes() if self.org else None

    def step_save(self, c, step, values, actor, actor_name, complete=False, partial=False):
        """Das Formular einer Aufgabe: speichern, und mit `complete` abschließen.
        Nur Felder aus `writes`; abschließen nur mit allen `requires`. `partial` (der Chat,
        0.27.0): nur die genannten Felder -- ein nicht genanntes Ja/Nein bleibt offen, statt
        wie die leere Checkbox der Seite als „nein“ zu gelten."""
        with self.lock, self.db:
            status, tech, st, ctx, model = self._case_process(c, step)
            s = model["steps"][step]
            if s["kind"] != "task":
                raise Refused("Dieser Schritt ist keine Aufgabe.")
            vals, errs = prozess.check_values(model, values, s["writes"], self._codes())
            if errs:
                raise Refused("Bitte prüfen: " + "; ".join(errs))
            if partial:
                vals = {k: v for k, v in vals.items() if k in values}
            self._write_context(c["id"], ctx, vals, step, actor, actor_name)
            if not complete:
                self._save(c["id"], tech, st, ctx)
                return st["at"]
            miss = prozess.missing(model, s, ctx)
            if miss:
                # das Eingetragene bleibt: die Ablehnung kommt NACH der Transaktion
                self._save(c["id"], tech, st, ctx)
            else:
                self._entry(c["id"], actor, actor_name, "step", f"{s['name']} abgeschlossen",
                            {"step": step, "event": "completed"}, internal=True)
                self._process_event(c["id"], st, "stepcompleted", step, model)
                status = self._working(c["id"], status, actor, actor_name)
                return self._go(c["id"], status, model, st, ctx, step, None, actor, actor_name, tech)
        labels = [prozess.field(model, n)["label"] for n in miss]
        raise Refused("Zum Abschließen fehlen noch: " + ", ".join(labels)
                      + ". Das Eingetragene ist gespeichert.")

    def step_decide(self, c, step, option, reason, actor, actor_name):
        """Eine Entscheidung ohne Regel: der Leiter wählt eine Option und begründet (§6.2)."""
        reason = (reason or "").strip()
        if not reason:
            raise Refused("Eine Entscheidung braucht eine Begründung.")
        if len(reason) > BODY_MAX:
            raise Refused(f"Höchstens {BODY_MAX} Zeichen.")
        with self.lock, self.db:
            status, tech, st, ctx, model = self._case_process(c, step)
            s = model["steps"][step]
            if s["kind"] != "decision" or s.get("rule_parsed"):
                raise Refused("Hier entscheidet nicht die Leitung.")
            if option not in prozess.options(model, step):
                raise Refused("Diese Option gibt es an dieser Entscheidung nicht.")
            self._entry(c["id"], actor, actor_name, "decision", reason,
                        {"step": step, "option": option, "by": "lead"}, internal=True)
            self._process_event(c["id"], st, "decisiontaken", step, model, {"option": option, "by": "lead"})
            status = self._working(c["id"], status, actor, actor_name)
            return self._go(c["id"], status, model, st, ctx, step, option, actor, actor_name, tech)

    def context_correct(self, c, name, value, reason, actor, actor_name):
        """Der Leiter berichtigt ein Feld außerhalb des Schritts -- nur mit Grund (§4)."""
        reason = (reason or "").strip()
        if not reason:
            raise Refused("Eine Berichtigung braucht einen Grund.")
        with self.lock, self.db:
            _, tech, st, ctx, model = self._case_process(c, None)
            if not prozess.field(model, name):
                raise Refused("Dieses Feld hat der Prozess nicht.")
            vals, errs = prozess.check_values(model, {name: value}, [name], self._codes())
            if errs:
                raise Refused("Bitte prüfen: " + "; ".join(errs))
            if name not in vals:
                vals = {name: ""}
            if self._write_context(c["id"], ctx, vals, st.get("at"), actor, actor_name,
                                   _clip(reason, 2000)):
                # 0.28.0: berichtigt die Leitung die Einheit eines jetzigen Schritts, löst
                # sich seine Rolle neu auf (0.30.0: jedes aktiven Schritts mit diesem Feld)
                act = prozess.active_of(st)
                for sid in list(act):
                    s = model["steps"].get(sid) or {}
                    if s.get("unit_field") != name:
                        continue
                    res = self._assign(c["id"], model, s, ctx)
                    if res:
                        act[sid]["assign"] = res
                        self._entry(c["id"], actor, actor_name, "step", f"{s['name']} neu zugeordnet: {res['path']}",
                                    {"step": s["id"], "event": "assigned",
                                     "assign": {k: res[k] for k in ("role", "unit", "via", "at")}}, internal=True)
                self._mirror(st)
                self._save(c["id"], tech, st, ctx)

    # ------------------------------------------- Takt, Wiedervorlage, Statusnotiz (0.30.0, Stufe 4)
    def process_tick(self, now=None):
        """Der Takt (§6.1, §6.3): Wartezeiten zu Ende, Fristen überschritten, Grenzereignisse
        fällig, Statusnotizen an die meldende Person, Wiedervorlagen. Jeder Vorgang in einer
        eigenen Transaktion. -> [(Nummer, was)]."""
        now = now or time.time()
        iso = _iso(now)
        did = []
        with self.lock:
            rows = [dict(r) for r in self.db.execute(
                "SELECT id, number, reporter, created FROM cases WHERE json_extract(tech, '$.process.key') IS NOT NULL "
                "AND status NOT IN ('closed', 'rejected') "
                "AND COALESCE(json_extract(tech, '$.process.done'), '') = '' ORDER BY created")]
        for r in rows:
            try:
                with self.lock, self.db:
                    status, tech, st, ctx, model = self._case_process({"id": r["id"]}, None)
                    did += [(r["number"], w) for w in self._tick_case(r, status, tech, st, ctx, model, now, iso)]
            except Refused as e:
                # 0.31.0: ein Übergang, der scheitert (z. B. ein aufgerufener Prozess fehlt), rollt
                # nur diesen Vorgang zurück; im nächsten Takt wieder
                did.append((r["number"], f"refused {e}"))
        did += self._services_tick(now)
        did += self._starts_tick(now)
        with self.lock, self.db:
            for c in self.db.execute(
                    "SELECT id, number, resubmit, resubmit_note FROM cases WHERE resubmit != '' AND resubmit <= ? "
                    "AND resubmit_fired != resubmit AND status NOT IN ('closed', 'rejected')", (iso[:10],)).fetchall():
                self.db.execute("UPDATE cases SET resubmit_fired=resubmit WHERE id=?", (c["id"],))
                self._entry(c["id"], "system", "Wiedervorlage", "resubmit", c["resubmit_note"] or "",
                            {"date": c["resubmit"], "event": "due"}, internal=True)
                did.append((c["number"], "resubmit"))
        return did

    def _tick_case(self, r, status, tech, st, ctx, model, now, iso):
        did, dirty = [], False
        act = prozess.active_of(st)
        for sid in list(act):
            a = act.get(sid)
            if a is None or st.get("done"):
                continue          # ein früherer Zeitgeber in diesem Takt hat ihn beendet
            s = model["steps"].get(sid) or {}
            name = s.get("name") or sid
            if a.get("until") and a["until"] <= iso:
                self._entry(r["id"], "system", "Zeitgeber", "step", f"{name}: Wartezeit vorbei",
                            {"step": sid, "event": "waited"}, internal=True)
                self._go(r["id"], status, model, st, ctx, sid, None, "system", "Zeitgeber", tech, now)
                did.append(f"waited {sid}")
                # 0.31.0: ein Übergang kann einen Kind-Vorgang angelegt und zurückbekommen haben
                try:
                    status, tech, st, ctx, model = self._case_process({"id": r["id"]}, None)
                except Refused:
                    return did
                act = prozess.active_of(st)
                continue
            if a.get("due") and a["due"] <= iso and not a.get("overdue"):
                a["overdue"] = iso
                self._entry(r["id"], "system", "Frist", "step",
                            f"Frist überschritten: {name} (Frist {s.get('deadline', '')}, seit "
                            f"{a.get('since', '')[:16].replace('T', ' ')})",
                            {"step": sid, "event": "overdue", "due": a["due"]}, internal=True)
                self._process_event(r["id"], st, "stepoverdue", sid, model)
                did.append(f"overdue {sid}")
                dirty = True
            for b, due in sorted((a.get("timers") or {}).items()):
                if due > iso or b in a.get("fired", ()) or sid not in act:
                    continue
                bs = model["steps"].get(b) or {}
                a.setdefault("fired", []).append(b)
                todo = [(f, model["flows"][f]["to"]) for f in bs.get("out", [])]
                if bs.get("interrupting", True):
                    act.pop(sid, None)
                    self._entry(r["id"], "system", "Frist", "step",
                                f"{bs.get('name') or b}: Frist abgelaufen, „{name}“ abgebrochen",
                                {"step": b, "event": "timer", "on": sid, "interrupting": True}, internal=True)
                else:
                    self._entry(r["id"], "system", "Frist", "step",
                                f"{bs.get('name') or b}: Frist abgelaufen, „{name}“ läuft weiter",
                                {"step": b, "event": "timer", "on": sid, "interrupting": False}, internal=True)
                self._run(r["id"], status, model, st, ctx, todo, tech, now)
                did.append(f"timer {b}")
                dirty = False
                try:
                    status, tech, st, ctx, model = self._case_process({"id": r["id"]}, None)
                except Refused:
                    return did
                act = prozess.active_of(st)
                break
        if dirty and not st.get("done"):
            self._save(r["id"], tech, st, ctx)
        every = model.get("status_every")
        if (every and not st.get("done") and r["reporter"] != REMOVED
                and not str(r["reporter"]).startswith(("app:", "case:"))
                and _epoch(st.get("noted") or r["created"]) + prozess.seconds(every) <= now):
            # §6.3: der Text der Leitung, sonst die Vorlage des Prozesses; {schritt} = wo er steht
            text = st.get("status_text") or model.get("status_text") or "Ihr Vorgang ist in Bearbeitung."
            text = text.replace("{schritt}", ", ".join(prozess.step_label(model, x) for x in prozess.active_of(st)))
            st["noted"] = iso
            self._save(r["id"], tech, st, ctx)
            self._entry(r["id"], "system", "Statusnotiz", "comment", _clip(text, 2000), {"status_note": True})
            did.append("status note")
        return did

    # ------------------------------------------- Aufruf und Kind-Vorgänge (0.31.0, Stufe 5, §7)
    def _depth(self, cid):
        """Wie viele Eltern über diesem Vorgang stehen."""
        n, cur = 0, cid
        while n <= CALL_DEPTH_MAX:
            r = self.db.execute("SELECT parent FROM cases WHERE id=?", (cur,)).fetchone()
            if not r or not r["parent"]:
                return n
            n, cur = n + 1, r["parent"]
        return n

    def _call(self, cid, model, s, ctx, child_id):
        """In der Sperre: der Aufruf `s` legt den Kind-Vorgang `child_id` an -- im Bereich
        des Aufrufs (sonst dem des Eltern-Vorgangs), mit eigenem Prozess oder ohne, mit den
        Feldern aus `oaap:passes`. Der Bereich des Eltern-Vorgangs beobachtet das Kind."""
        if self._depth(cid) + 1 > CALL_DEPTH_MAX:
            raise Refused(f"{s['name']}: Kind-Vorgänge höchstens {CALL_DEPTH_MAX} Ebenen tief.")
        p = self.db.execute("SELECT number, title, queue FROM cases WHERE id=?", (cid,)).fetchone()
        passed = {n: ctx[n] for n in s.get("passes", ()) if ctx.get(n) not in (None, "")}
        tech, pm, start = {"attested": {"parent": p["number"], "step": s["id"]}}, None, None
        if s.get("process"):
            r = self.db.execute("SELECT * FROM processes WHERE key=? ORDER BY version DESC LIMIT 1",
                                (s["process"],)).fetchone()
            if not r:
                raise Refused(f"{s['name']}: den aufgerufenen Prozess „{s['process']}“ gibt es nicht.")
            pm = {"key": r["key"], "version": r["version"], "name": r["name"], "model": json.loads(r["model"])}
            names = [n for n in passed if prozess.field(pm["model"], n)]
            start, errs = prozess.check_values(pm["model"], passed, names, self._codes())
            tech["subkind"] = pm["key"]
            tech["context"] = {}
            tech["process"] = {"key": pm["key"], "version": pm["version"], "name": pm["name"],
                               "at": "", "since": "", "done": ""}
            if errs:
                self._entry(cid, "system", "Prozess", "step", f"{s['name']}: nicht übergeben: " + "; ".join(errs),
                            {"step": s["id"], "event": "call_fields"}, internal=True)
        title = _clip(s.get("title") or f"{s['name']}: {p['title']}", TITLE_MAX)
        lines = [f"Aus Vorgang {p['number']} („{p['title']}“), Schritt „{s['name']}“."]
        for n, v in passed.items():
            f = prozess.field(model, n) or {}
            lines.append(f"{f.get('label') or n}: {'ja' if v is True else 'nein' if v is False else v}")
        queue = s.get("queue") or p["queue"]
        made = self._create_in("internal", title, _clip("\n".join(lines), BODY_MAX), f"case:{p['number']}",
                               f"Vorgang {p['number']}", queue, "", "", {}, tech, pm, start or None,
                               f"übergeben von {p['number']}", parent=cid, cid=child_id)
        q = self.db.execute("SELECT queue FROM cases WHERE id=?", (child_id,)).fetchone()["queue"]
        if p["queue"] != q:
            self.db.execute("INSERT OR IGNORE INTO observers VALUES (?,?)", (child_id, p["queue"]))
        self._entry(cid, "system", "Prozess", "step",
                    f"Kind-Vorgang {made['number']} angelegt (Bereich {q})" + (f", Prozess {pm['key']}" if pm else ""),
                    {"step": s["id"], "event": "child", "child": made["number"]}, internal=True)
        return made

    def _child_status(self, cid, to, text):
        """Aus `_entry`, in der Sperre. Ein Kind beantwortet -> es schließt sich und gibt das
        Ergebnis zurück; ein Kind beendet -> Rückgabe; ein Eltern-Vorgang beendet -> seine
        offenen Kinder bekommen einen Hinweis."""
        r = self.db.execute("SELECT number, parent, status FROM cases WHERE id=?", (cid,)).fetchone()
        if not r:
            return
        if to in ENDED:
            for k in self.db.execute("SELECT id FROM cases WHERE parent=? AND status NOT IN ('closed', 'rejected')",
                                     (cid,)).fetchall():
                self._entry(k["id"], "system", "Prozess", "comment",
                            f"Der übergeordnete Vorgang {r['number']} ist beendet; dieser läuft weiter.",
                            {"parent_ended": r["number"]}, internal=True)
        if not r["parent"]:
            return
        if to == "answered":
            # ein Kind hat keine meldende Person, die abnimmt: beantwortet heißt fertig
            if self.db.execute("UPDATE cases SET status='closed', mark='returned', ended=? WHERE id=? "
                               "AND status='answered'", (_now(), cid)).rowcount:
                self._entry(cid, "system", "Prozess", "status", "Ergebnis an den übergeordneten Vorgang gegeben.",
                            {"from": "answered", "to": "closed", "mark": "returned"})
        self._return_to_parent(cid, r["parent"], r["number"], to, text)

    def _return_to_parent(self, child, parent, number, outcome, text):
        try:
            status, tech, st, ctx, model = self._case_process({"id": parent}, None)
        except Refused:
            self._entry(child, "system", "Prozess", "comment",
                        "Der übergeordnete Vorgang wartet nicht mehr auf dieses Ergebnis.", {}, internal=True)
            return
        sid = next((x for x, a in prozess.active_of(st).items() if a.get("child") == child), None)
        if not sid:
            return
        s = model["steps"][sid]
        cr = self.db.execute("SELECT tech FROM cases WHERE id=?", (child,)).fetchone()
        cctx = json.loads(cr["tech"] or "{}").get("context") or {}
        vals, errs = prozess.check_values(model, {n: cctx[n] for n in s.get("returns", ()) if n in cctx},
                                          s.get("returns", ()), self._codes())
        word = {"rejected": "abgelehnt", "closed": "abgeschlossen", "answered": "beantwortet"}.get(outcome, outcome)
        self._entry(parent, "system", f"Kind-Vorgang {number}", "step",
                    f"Kind-Vorgang {number} {word}" + (f": {_clip(text, 2000)}" if text else ""),
                    {"step": sid, "event": "returned", "child": number, "outcome": outcome,
                     "fields": sorted(vals), **({"errors": errs} if errs else {})}, internal=True)
        if vals:
            self._write_context(parent, ctx, vals, sid, "system", f"Kind-Vorgang {number}", f"Ergebnis von {number}")
        self._process_event(parent, st, "stepcompleted", sid, model, {"child": number})
        self._go(parent, status, model, st, ctx, sid, None, "system", f"Kind-Vorgang {number}", tech)

    # ------------------------------------------- Service-Aufgaben (0.31.0, Stufe 5, §6.5)
    def _services_tick(self, now):
        """Fällige Service-Aufgaben: in der Sperre lesen, OHNE Sperre rufen, in der Sperre
        eintragen (ein langsamer Dienst hält die App nicht an)."""
        iso, jobs, did = _iso(now), [], []
        with self.lock:
            for r in self.db.execute(
                    "SELECT id, number, tech FROM cases WHERE json_extract(tech, '$.process.key') IS NOT NULL "
                    "AND status NOT IN ('closed', 'rejected') AND tech LIKE '%\"service\"%' ORDER BY created"):
                tech = json.loads(r["tech"] or "{}")
                st = tech.get("process") or {}
                for sid, a in (st.get("active") or {}).items():
                    sv = a.get("service")
                    if not sv or sv.get("failed") or sv.get("next", "") > iso:
                        continue
                    jobs.append({"id": r["id"], "number": r["number"], "step": sid, "tries": sv.get("tries", 0),
                                 "key": st.get("key"), "version": st.get("version"),
                                 "context": tech.get("context") or {}})
        for j in jobs:
            p = self.process(j["key"], j["version"])
            s = (p["model"]["steps"].get(j["step"]) if p else None) or {}
            url = self.destination_url(s.get("destination", ""))
            doc = {"case": j["number"], "process": j["key"], "version": j["version"], "step": j["step"],
                   "name": s.get("name", j["step"]),
                   "fields": {n: j["context"][n] for n in s.get("reads", ()) if n in j["context"]}}
            if not url:
                ok, ans = False, f"die Destination „{s.get('destination', '')}“ ist dieser Instanz nicht zugeordnet"
            else:
                ok, ans = self.service_call(url.rstrip("/") + s.get("path", "/"), doc)
            did.append((j["number"], self._service_result(j, ok, ans, now)))
        return did

    def _service_result(self, j, ok, ans, now):
        with self.lock, self.db:
            try:
                status, tech, st, ctx, model = self._case_process({"id": j["id"]}, j["step"])
            except Refused:
                return "service gone"
            a = prozess.active_of(st)[j["step"]]
            sv, s = a.get("service") or {}, model["steps"][j["step"]]
            if sv.get("tries", 0) != j["tries"] or sv.get("failed"):
                return "service moved"          # die Leitung hat inzwischen neu gestartet oder übersprungen
            where = f"{s.get('destination', '')}{s.get('path', '')}"
            if ok:
                vals, errs = prozess.check_values(model, ans.get("fields") if isinstance(ans.get("fields"), dict)
                                                  else {}, s.get("writes", ()), self._codes())
                miss = [n for n in s.get("writes", ()) if n not in vals]
                if errs or miss:
                    ok, ans = False, "Antwort abgelehnt: " + "; ".join(
                        errs + [f"{(prozess.field(model, n) or {}).get('label', n)} fehlt" for n in miss])
            if ok:
                self._write_context(j["id"], ctx, vals, j["step"], "system", f"Dienst {where}", f"Antwort von {where}")
                note = _clip(str(ans.get("text") or ""), 2000)
                self._entry(j["id"], "system", f"Dienst {where}", "step",
                            f"{s['name']} abgeschlossen" + (f": {note}" if note else ""),
                            {"step": j["step"], "event": "completed", "service": where}, internal=True)
                self._process_event(j["id"], st, "stepcompleted", j["step"], model)
                self._go(j["id"], status, model, st, ctx, j["step"], None, "system", f"Dienst {where}", tech, now)
                return "service ok"
            n = sv.get("tries", 0) + 1
            sv["tries"], sv["error"] = n, _clip(ans, 300)
            if n <= len(SERVICE_RETRY):
                sv["next"] = _iso(now + SERVICE_RETRY[n - 1])
                self._entry(j["id"], "system", f"Dienst {where}", "step",
                            f"{s['name']}: Versuch {n} gescheitert ({sv['error']}); nächster "
                            f"{sv['next'][11:16]} UTC", {"step": j["step"], "event": "service_error", "try": n},
                            internal=True)
            else:
                sv["failed"] = _iso(now)
                self._entry(j["id"], "system", f"Dienst {where}", "step",
                            f"{s['name']}: nach {n} Versuchen gescheitert ({sv['error']}). Die Leitung kann es "
                            "erneut versuchen oder ohne den Dienst weitergehen.",
                            {"step": j["step"], "event": "service_failed"}, internal=True)
                self._process_event(j["id"], st, "stepfailed", j["step"], model, {"error": sv["error"]})
            a["service"] = sv
            self._save(j["id"], tech, st, ctx)
            return "service failed" if sv.get("failed") else "service retry"

    def service_retry(self, c, step, actor, actor_name):
        """Die Leitung: den Dienst gleich noch einmal rufen (die Zählung beginnt neu)."""
        with self.lock, self.db:
            _, tech, st, ctx, model = self._case_process(c, step)
            a = prozess.active_of(st)[step]
            if model["steps"][step]["kind"] != "service":
                raise Refused("Dieser Schritt ruft keinen Dienst.")
            a["service"] = {"tries": 0, "next": _iso(time.time())}
            self._save(c["id"], tech, st, ctx)
            self._entry(c["id"], actor, actor_name, "step", f"{model['steps'][step]['name']}: erneut versuchen",
                        {"step": step, "event": "service_retry"}, internal=True)

    def service_skip(self, c, step, reason, actor, actor_name):
        """Die Leitung geht ohne den Dienst weiter -- nur mit Grund; die Felder des Dienstes
        bleiben, wie sie sind (die Leitung kann sie berichtigen)."""
        reason = (reason or "").strip()
        if not reason:
            raise Refused("Ohne den Dienst weitergehen braucht einen Grund.")
        with self.lock, self.db:
            status, tech, st, ctx, model = self._case_process(c, step)
            if model["steps"][step]["kind"] != "service":
                raise Refused("Dieser Schritt ruft keinen Dienst.")
            self._entry(c["id"], actor, actor_name, "step",
                        f"{model['steps'][step]['name']} ohne den Dienst weiter: {_clip(reason, 2000)}",
                        {"step": step, "event": "service_skipped"}, internal=True)
            self._process_event(c["id"], st, "stepcompleted", step, model, {"by": "lead"})
            status = self._working(c["id"], status, actor, actor_name)
            return self._go(c["id"], status, model, st, ctx, step, None, actor, actor_name, tech)

    # ------------------------------------------- Start mit Zeitgeber (0.31.0, Stufe 5)
    def _plan_start(self, key, version, model, now):
        """In der Sperre: startet die NEUESTE Version mit Zeitgeber, steht ihr nächster Lauf
        hier; eine neue Version ohne Zeitgeber hält den Start an."""
        s = model["steps"][model["start"]]
        if s.get("trigger") != "timer":
            self.db.execute("DELETE FROM process_starts WHERE key=?", (key,))
            return
        every = int(s.get("every") or 0)
        nxt = _epoch(s["first"]) if s.get("first") else now + every
        if every:
            while nxt <= now:
                nxt += every
        elif nxt <= now:
            self.db.execute("DELETE FROM process_starts WHERE key=?", (key,))
            return
        self.db.execute("INSERT OR REPLACE INTO process_starts (key, version, next, every, runs, last) "
                        "VALUES (?,?,?,?,COALESCE((SELECT runs FROM process_starts WHERE key=?), 0),"
                        "COALESCE((SELECT last FROM process_starts WHERE key=?), ''))",
                        (key, version, _iso(nxt), every, key, key))

    def process_start(self, key):
        """Der geplante Start eines Prozesses (für seine Seite) oder None."""
        with self.lock:
            r = self.db.execute("SELECT * FROM process_starts WHERE key=?", (key,)).fetchone()
        return dict(r) if r else None

    def _starts_tick(self, now):
        """Fällige Starts: höchstens ein Vorgang je Prozess und Takt; verpasste Läufe (die App
        lief nicht) werden übersprungen, nicht nachgeholt."""
        iso, did = _iso(now), []
        with self.lock, self.db:
            due = [dict(r) for r in self.db.execute("SELECT * FROM process_starts WHERE next <= ?", (iso,))]
            for r in due:
                if r["every"]:
                    nxt = _epoch(r["next"])
                    while nxt <= now:
                        nxt += r["every"]
                    self.db.execute("UPDATE process_starts SET next=?, runs=runs+1, last=? WHERE key=?",
                                    (_iso(nxt), iso, r["key"]))
                else:
                    self.db.execute("DELETE FROM process_starts WHERE key=?", (r["key"],))
        for r in due:
            p = self.process(r["key"], r["version"])
            if not p:
                continue
            s = p["model"]["steps"][p["model"]["start"]]
            try:
                made = self.create(kind="internal", title=f"{s.get('title') or p['name']} ({iso[:10]})",
                                   body=f"Gestartet vom Zeitgeber des Prozesses „{p['name']}“ am "
                                        f"{iso[:16].replace('T', ' ')} UTC.",
                                   reporter="app:vorgaenge", reporter_name="Zeitgeber",
                                   queue=s.get("queue") or DEFAULT_QUEUE, process=r["key"], version=r["version"],
                                   start_via="timer")
                did.append((made["number"], f"started {r['key']}"))
            except Refused as e:
                did.append(("", f"start refused {r['key']}: {e}"))
        return did

    def set_resubmit(self, c, date, note, actor, actor_name):
        """Wiedervorlage am Tag `date` (JJJJ-MM-TT, leer = keine): an dem Tag meldet der Takt
        den Vorgang fällig, er steht oben in der Liste und in der Prozessansicht (§6.3)."""
        date, note = (date or "").strip(), _clip((note or "").strip(), 300)
        if date:
            try:
                time.strptime(date, "%Y-%m-%d")
            except ValueError:
                raise Refused("Wiedervorlage: ein Datum (JJJJ-MM-TT).")
        with self.lock, self.db:
            r = self.db.execute("SELECT status FROM cases WHERE id=?", (c["id"],)).fetchone()
            if not r or r["status"] in ENDED:
                raise Refused("Ein beendeter Vorgang kommt nicht wieder vor.")
            self.db.execute("UPDATE cases SET resubmit=?, resubmit_note=?, resubmit_fired='' WHERE id=?",
                            (date, note if date else "", c["id"]))
            self._entry(c["id"], actor, actor_name, "resubmit", note if date else "",
                        {"date": date, "event": "set" if date else "cleared"}, internal=True)

    def set_status_text(self, c, text, actor, actor_name):
        """Der Text der regelmäßigen Statusnotiz für diesen Vorgang (leer = die Vorlage)."""
        text = (text or "").strip()
        if len(text) > prozess.STATUS_TEXT_MAX:
            raise Refused(f"Höchstens {prozess.STATUS_TEXT_MAX} Zeichen.")
        with self.lock, self.db:
            _, tech, st, ctx, model = self._case_process(c, None)
            if not model.get("status_every"):
                raise Refused("Dieser Prozess schickt keine Statusnotizen (oaap:statusEvery fehlt).")
            st["status_text"] = text
            self._save(c["id"], tech, st, ctx)
            self._entry(c["id"], actor, actor_name, "step",
                        "Text der Statusnotiz " + ("festgelegt" if text else "auf die Vorlage zurückgesetzt"),
                        {"event": "status_text"}, internal=True)
