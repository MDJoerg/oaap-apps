"""Das Kontaktformular (I-84, webbau 0.3.0): was ein Besucher abschickt, wird ein
Vorgang im Mandanten.

Der Weg: das veröffentlichte Formular schickt an /_form/send (öffentlich, ohne
Skript). Die App prüft, bremst Spam und legt über ihre eigene Tür
`/platform/cases/submit` (OAAP_CASES_KEY, runtime 2.24) einen Vorgang der Art
„Frage“ im Eingang an, den der Baustein nennt. Geht das gerade nicht, wartet die
Nachricht in /data/outbox und wird nachgereicht -- verloren geht sie nicht.

Gegen Spam ohne fremden Dienst und ohne Skript auf der Seite:
  - ein Köderfeld, das Menschen nicht sehen (gefüllt → still verworfen),
  - das Formular muss es in der veröffentlichten Fassung geben (Seite + Baustein),
  - höchstens 5 Nachrichten je Absender in 10 Minuten, 60 je Stunde insgesamt
    (der Absender nur als Prüfsumme im Speicher, nie auf Platte),
  - höchstens drei Links in der Nachricht.
Nur Standardbibliothek, kennt kein HTTP-Framework.
"""
import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request

from . import render

EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")
PER_SENDER = (5, 600)       # Anzahl, Sekunden
OVERALL = (60, 3600)
LINKS_MAX = 3
OUTBOX_MAX = 500
RETRY_EVERY = 300


class Refused(ValueError):
    """Ein Satz für den Besucher."""


class Busy(Refused):
    """Zu viel auf einmal (HTTP 429)."""


class Limiter:
    """Gleitende Fenster im Speicher. Neustart = vergessen, das ist gewollt."""

    def __init__(self):
        self.lock = threading.Lock()
        self.by = {}
        self.all = []

    def hit(self, sender, now=None):
        now = now or time.time()
        key = hashlib.sha256(("webbau|" + (sender or "?")).encode()).hexdigest()[:16]
        with self.lock:
            self.all = [t for t in self.all if now - t < OVERALL[1]]
            mine = [t for t in self.by.get(key, []) if now - t < PER_SENDER[1]]
            if len(mine) >= PER_SENDER[0]:
                raise Busy("Sie haben gerade schon mehrere Nachrichten geschickt. Bitte versuchen Sie es "
                              "in ein paar Minuten noch einmal.")
            if len(self.all) >= OVERALL[0]:
                raise Busy("Gerade kommen sehr viele Nachrichten an. Bitte versuchen Sie es später noch einmal.")
            mine.append(now)
            self.all.append(now)
            self.by = {k: v for k, v in self.by.items() if v and now - v[-1] < PER_SENDER[1]}
            self.by[key] = mine


def find_form(site, slug, bid, kind="form"):
    """(Seite, Baustein) des Formulars in der veröffentlichten Fassung, sonst Refused.
    kind="quotes": ein Stimmen-Baustein, der gerade Stimmen sammelt."""
    for p in (site or {}).get("pages") or []:
        if p["slug"] == (slug or ""):
            for b in p["blocks"]:
                if b["id"] == bid and b["type"] == kind and (kind != "quotes" or b.get("collect")):
                    return p, b
    raise Refused("Dieses Formular gibt es nicht mehr. Bitte laden Sie die Seite neu.")


def check(fields):
    """Formularfelder → saubere Werte oder Refused. Das Köderfeld prüft der Aufrufer."""
    L = render.FORM_LIMITS
    out = {}
    for k in ("name", "email", "phone", "message"):
        v = (fields.get(k) or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if k != "message":
            v = " ".join(v.split())
        if len(v) > L[k]:
            raise Refused(f"Das Feld „{k}“ ist zu lang.")
        out[k] = v
    if not out["name"]:
        raise Refused("Bitte geben Sie Ihren Namen an.")
    if not EMAIL_RE.match(out["email"]):
        raise Refused("Bitte geben Sie eine gültige E-Mail-Adresse an, damit wir antworten können.")
    if not out["message"]:
        raise Refused("Bitte schreiben Sie eine Nachricht.")
    if fields.get("consent") != "1":
        raise Refused("Bitte stimmen Sie zu, dass wir Ihre Angaben zur Bearbeitung speichern.")
    if len(re.findall(r"https?://|www\.", out["message"], re.I)) > LINKS_MAX:
        raise Refused(f"Bitte höchstens {LINKS_MAX} Links in der Nachricht.")
    return out


def case_of(site, page, block, v):
    """Der Vorgang, wie er an /platform/cases/submit geht."""
    where = page["title"] if page["slug"] else "Startseite"
    lines = [f"Nachricht über das Kontaktformular der Webseite (Seite „{where}“).", "",
             f"Name: {v['name']}", f"E-Mail: {v['email']}"]
    if v["phone"]:
        lines.append(f"Telefon: {v['phone']}")
    lines += ["", v["message"]]
    title = f"Kontakt über die Webseite: {v['name']}"
    return {"kind": "question", "title": title[:200], "body": "\n".join(lines),
            "queue": block.get("queue") or "",
            "object": {"kind": "webbau.form", "id": f"{page['slug'] or '-'}/{block['id']}"}}


# ---------------------------------------------- Prozessformular (0.11.0, RFC-0152 Stufe 3)
NUMBER_RE = re.compile(r"^-?\d+(?:[.,]\d+)?$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def check_process(form, fields):
    """Felder f_<name> gegen die eingefrorene Feldliste -> {name: Wert} oder Refused.
    Die Vorgänge prüfen noch einmal (D4); hier nur, damit der Besucher es gleich hört."""
    if not form or not form.get("fields"):
        raise Refused("Dieses Formular ist gerade nicht verfügbar. Bitte laden Sie die Seite neu.")
    out = []
    vals = {}
    for f in form["fields"]:
        label = f.get("label") or f["name"]
        v = (fields.get("f_" + f["name"]) or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        t = f.get("type")
        if not v:
            if f.get("required"):
                out.append(f"Bitte füllen Sie „{label}“ aus.")
            continue
        if t in ("text", "person", "unit") and len(v) > int(f.get("max") or 200):
            out.append(f"„{label}“ ist zu lang (höchstens {f.get('max') or 200} Zeichen).")
        elif t == "number":
            if not NUMBER_RE.match(v):
                out.append(f"„{label}“: bitte eine Zahl.")
            v = v.replace(",", ".")
        elif t == "date" and not DATE_RE.match(v):
            out.append(f"„{label}“: bitte ein Datum.")
        elif t == "yesno" and v not in ("ja", "nein"):
            out.append(f"„{label}“: bitte Ja oder Nein.")
        elif t in ("choice", "unit") and f.get("choices") and v not in f["choices"]:
            out.append(f"„{label}“: bitte einen der angebotenen Werte wählen.")
        if t not in ("text", "person"):
            v = " ".join(v.split())
        vals[f["name"]] = v
    if out:
        raise Refused(" ".join(out))
    if fields.get("consent") != "1":
        raise Refused("Bitte stimmen Sie zu, dass wir Ihre Angaben zur Bearbeitung speichern.")
    text = " ".join(v for v in vals.values())
    if len(re.findall(r"https?://|www\.", text, re.I)) > LINKS_MAX:
        raise Refused(f"Bitte höchstens {LINKS_MAX} Links.")
    return vals


def case_of_process(site, page, block, vals):
    """(Vorgang mit Prozess, Rückfall ohne Prozess). Der Rückfall geht an die Vorgänge, wenn
    sie den Prozess ablehnen (Version veraltet, Einheit gelöscht …) -- verloren geht nichts."""
    form = block["form"]
    where = page["title"] if page["slug"] else "Startseite"
    first = next((vals[f["name"]] for f in form["fields"]
                  if f.get("type") in ("text", "person") and vals.get(f["name"])), "")
    title = f"{form.get('name') or form['key']} über die Webseite" + (f": {first}" if first else "")
    lines = [f"Über das Prozessformular der Webseite (Seite „{where}“).", ""]
    for f in form["fields"]:
        if f["name"] in vals:
            lines.append(f"{f.get('label') or f['name']}: {vals[f['name']]}")
    obj = {"kind": "webbau.process", "id": f"{page['slug'] or '-'}/{block['id']}"}
    case = {"process": form["key"], "version": form.get("version"), "fields": vals,
            "title": title[:200], "body": "\n".join(lines), "queue": block.get("queue") or "", "object": obj}
    fallback = {"kind": "question", "title": title[:200], "queue": block.get("queue") or "", "object": obj,
                "body": "\n".join(lines + ["", f"Der Prozess „{form['key']}“ (Version {form.get('version')}) "
                                            "hat das Formular nicht angenommen; darum ein Vorgang ohne Prozess."])}
    return case, fallback


def freeze_forms(site, info):
    """Beim Veröffentlichen (D9): je Prozessformular die Feldliste, wie die Vorgänge sie
    jetzt anbieten, in den Baustein (`form`). Sind die Vorgänge nicht erreichbar, bleibt
    die bisherige; bietet der Prozess kein Startformular mehr an, fällt sie weg (das
    Formular erscheint dann nicht). Gibt eine Kopie zurück."""
    import copy
    s = copy.deepcopy(site)
    known = {x.get("key"): x for x in info.get("forms") or []} if info.get("ok") else None
    for p in s.get("pages") or []:
        for b in p["blocks"]:
            if b.get("type") != "process" or known is None:
                continue
            x = known.get(b.get("process") or "")
            b["form"] = ({k: x.get(k) for k in ("key", "version", "name", "fields")} if x else None)
    return s


# ------------------------------------------------------------------ Stimmen (0.7.0)
VOICES_MAX = 200


def check_voice(fields):
    """Eine Stimme → saubere Werte oder Refused. Keine E-Mail: was erscheinen soll,
    braucht keine, und was die App nicht hat, kann sie nicht verlieren."""
    L = render.VOICE_LIMITS
    out = {}
    for k in ("name", "role", "text"):
        v = (fields.get(k) or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if k != "text":
            v = " ".join(v.split())
        if len(v) > L[k]:
            raise Refused(f"Das Feld „{k}“ ist zu lang.")
        out[k] = v
    st = (fields.get("stars") or "").strip()
    out["stars"] = st if st in ("1", "2", "3", "4", "5") else ""
    if not out["name"]:
        raise Refused("Bitte geben Sie Ihren Namen an.")
    if len(out["text"]) < 3:
        raise Refused("Bitte schreiben Sie ein paar Worte.")
    if fields.get("consent") != "1":
        raise Refused("Bitte stimmen Sie zu, dass Ihr Text mit Namen auf der Seite erscheinen darf.")
    if re.search(r"https?://|www\.", out["text"], re.I):
        raise Refused("Bitte keine Links in der Stimme.")
    return out


def case_of_voice(site, page, block, v, vid, edit_url=""):
    where = page["title"] if page["slug"] else "Startseite"
    lines = [f"Neue Stimme über die Webseite (Seite „{where}“). Sie erscheint erst, wenn sie im "
             "Webbaukasten freigegeben wird (Reiter „Stimmen“"
             + (f": {edit_url}" if edit_url else "") + ").", "",
             f"Name: {v['name']}"]
    if v["role"]:
        lines.append(f"Angabe: {v['role']}")
    if v["stars"]:
        lines.append(f"Sterne: {v['stars']} von 5")
    lines += ["", v["text"]]
    return {"kind": "question", "title": f"Neue Stimme für die Webseite: {v['name']}"[:200],
            "body": "\n".join(lines), "queue": block.get("queue") or "",
            "object": {"kind": "webbau.voice", "id": vid}}


class Voices:
    """Stimmen, die auf Freigabe warten (/data/voices.json). Freigeben = als Eintrag in
    den Baustein (das macht die App über model), Ablehnen = weg."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                v = json.load(f)
            return v if isinstance(v, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, items):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def all(self):
        with self.lock:
            return self._load()

    def add(self, page, block, v, now=None):
        with self.lock:
            items = self._load()
            if len(items) >= VOICES_MAX:
                raise Busy("Gerade warten sehr viele Stimmen auf Freigabe. Bitte versuchen Sie es später "
                           "noch einmal.")
            vid = secrets.token_hex(6)
            items.append({"id": vid, "page": page["slug"], "block": block["id"],
                          "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now or time.time())),
                          **{k: v[k] for k in ("name", "role", "stars", "text")}})
            self._save(items)
            return vid

    def take(self, vid):
        """Nimmt eine Stimme heraus und gibt sie zurück (None = gibt es nicht mehr)."""
        with self.lock:
            items = self._load()
            hit = next((x for x in items if x.get("id") == vid), None)
            if hit is not None:
                self._save([x for x in items if x is not hit])
            return hit

    def put_back(self, item):
        with self.lock:
            items = self._load()
            if not any(x.get("id") == item.get("id") for x in items):
                items.append(item)
                items.sort(key=lambda x: x.get("at") or "")
                self._save(items)

    def counts(self):
        out = {}
        for x in self.all():
            out[x.get("block")] = out.get(x.get("block"), 0) + 1
        return out


class Cases:
    """Die Tür zu den Vorgängen (runtime 2.24) und der Ausgang für später."""

    def __init__(self, url, key, outbox_dir):
        self.url, self.key, self.dir = url, key, outbox_dir
        self.lock = threading.Lock()
        self._info = {"at": 0, "v": None}

    @property
    def enabled(self):
        return bool(self.url and self.key)

    def _call(self, data=None, timeout=15):
        req = urllib.request.Request(self.url, method="POST" if data is not None else "GET",
                                     data=json.dumps(data).encode() if data is not None else None,
                                     headers={"Authorization": f"Bearer {self.key}",
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")

    def info(self, max_age=120):
        """{"ok", "queues": {id: Titel}, "default", "why"?, "waiting"} -- zwischengespeichert."""
        now = time.time()
        v = self._info["v"]
        if v is None or now - self._info["at"] > max_age:
            if not self.enabled:
                v = {"ok": False, "why": "Diese Instanz darf keine Vorgänge anlegen (die App „Vorgänge“ "
                                         "fehlt im Mandanten oder die Instanz ist älter als 0.3.0)."}
            else:
                try:
                    j = self._call()
                    v = {"ok": True, "default": j.get("default") or "",
                         "queues": {q["id"]: q.get("title") or q["id"] for q in j.get("queues") or []},
                         # 0.11.0: die öffentlichen Startformulare (vorgaenge ab 0.29.0)
                         "forms": [x for x in j.get("forms") or [] if isinstance(x, dict) and x.get("key")]}
                except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as e:
                    code = getattr(e, "code", None)
                    v = {"ok": False, "why": "Die Vorgänge sind gerade nicht erreichbar"
                                             + (f" ({code})." if code else ".")}
            self._info = {"at": now, "v": v}
        return dict(v, waiting=self.waiting())

    def submit(self, case, fallback=None):
        """True = als Vorgang angelegt, False = wartet im Ausgang. `fallback` (0.11.0): der
        Vorgang ohne Prozess, falls die Vorgänge den mit Prozess ablehnen."""
        if self.enabled:
            try:
                self._call(case)
                return True
            except urllib.error.HTTPError as e:
                if fallback and 400 <= e.code < 500 and e.code not in (403, 404, 408, 429):
                    try:
                        self._call(fallback)
                        return True
                    except (urllib.error.URLError, OSError, ValueError):
                        pass
                elif 400 <= e.code < 500 and e.code not in (403, 404, 408, 429):
                    # Die Tür lehnt den Inhalt ab (z. B. Eingang falsch geschrieben):
                    # einmal in den Standard-Eingang, sonst warten.
                    if case.get("queue"):
                        try:
                            self._call(dict(case, queue=""))
                            return True
                        except (urllib.error.URLError, OSError, ValueError):
                            pass
            except (urllib.error.URLError, OSError, ValueError):
                pass
        self.park(dict(case, _fallback=fallback) if fallback else case)
        return False

    # ---------------------------------------------------------- Ausgang
    def park(self, case):
        with self.lock:
            os.makedirs(self.dir, exist_ok=True)
            names = sorted(os.listdir(self.dir))
            if len(names) >= OUTBOX_MAX:
                raise Busy("Die Nachricht kann gerade nicht angenommen werden. Bitte versuchen Sie es "
                              "später noch einmal.")
            name = f"{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{os.urandom(4).hex()}.json"
            tmp = os.path.join(self.dir, "." + name)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(case, f, ensure_ascii=False)
            os.replace(tmp, os.path.join(self.dir, name))

    def waiting(self):
        try:
            return sum(1 for n in os.listdir(self.dir) if n.endswith(".json") and not n.startswith("."))
        except OSError:
            return 0

    def flush(self):
        """Reicht nach, was wartet; hört beim ersten Fehler auf. → Anzahl weitergegeben."""
        if not self.enabled:
            return 0
        done = 0
        with self.lock:
            try:
                names = sorted(n for n in os.listdir(self.dir) if n.endswith(".json") and not n.startswith("."))
            except OSError:
                return 0
            for n in names:
                path = os.path.join(self.dir, n)
                try:
                    with open(path, encoding="utf-8") as f:
                        case = json.load(f)
                    fallback = case.pop("_fallback", None)
                    self._call(case)
                except urllib.error.HTTPError as e:
                    if e.code != 400:
                        break
                    try:
                        self._call(fallback or dict(case, queue=""))
                    except urllib.error.HTTPError as e2:
                        if e2.code != 400:
                            break
                        # Die Tür lehnt den Inhalt dauerhaft ab: beiseitelegen, nicht
                        # alles dahinter aufhalten (bleibt in /data/outbox lesbar).
                        os.replace(path, path[:-5] + ".rejected")
                        print(f"Nachricht {n} von den Vorgängen abgelehnt: {e2.code}", flush=True)
                        continue
                    except (urllib.error.URLError, OSError, ValueError):
                        break
                except (urllib.error.URLError, OSError, ValueError):
                    break
                os.remove(path)
                done += 1
        return done

    def start_retry(self):
        def loop():
            while True:
                time.sleep(RETRY_EVERY)
                try:
                    n = self.flush()
                    if n:
                        print(f"{n} Nachricht(en) aus dem Formular nachgereicht", flush=True)
                except Exception as e:      # der Faden darf nie sterben
                    print(f"Nachreichen fehlgeschlagen: {e}", flush=True)
        threading.Thread(target=loop, daemon=True, name="webbau-outbox").start()
