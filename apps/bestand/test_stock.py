#!/usr/bin/env python3
"""Die Regeln von bestand ohne Zwilling (RFC-0123 §4-§7, §9, §10).

Aufruf: python3 apps/bestand/test_stock.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "sortiment"))
import articles as ar   # noqa: E402
import stock as st      # noqa: E402

fails = 0


def _raises(fn):
    try:
        fn()
        return False
    except st.Refused:
        return True


def ok(label, cond, detail=""):
    global fails
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}" + ("" if cond or detail == "" else f"  -- {detail}"))


SPECS = {a["key"]: ar.spec(a, ar.current(a)) for a in ar.seed()}
ok("Sortiment: sechs Datenartikel und eine Leistung, alle bestellbar", len(SPECS) == 7
   and SPECS["einrichtung"]["route"] == "service" and SPECS["einrichtung"]["quote_required"]
   and SPECS["einrichtung"]["queue"] == "service" and not SPECS["standort"]["quote_required"])
for a in ar.seed():
    try:
        ar.check_version(a["versions"][0], {x["key"] for x in ar.seed()} - {a["key"]})
        good = True
    except ar.Bad as e:
        good = str(e)
    ok(f"Sortiment: {a['key']} besteht die Prüfung", good is True, good)


def fresh():
    doc = {"accounts": {"A": {"title": "Kunde A", "root": "ra", "counter": 0},
                        "B": {"title": "Kunde B", "root": "rb", "counter": 0}},
           "nodes": {}, "people": {}, "carts": {}, "orders": {}}
    for oid, acc in (("ra", "A"), ("rb", "B")):
        doc["nodes"][oid] = {"account": acc, "parent": None, "article": "account",
                             "status": "handed_over", "title": "Kunde " + acc, "data": {}}
    doc["nodes"]["s1"] = {"account": "A", "parent": "ra", "article": "standort",
                          "status": "handed_over", "title": "Standort DE01",
                          "data": {"kennung": "DE01", "name": "Köln"}}
    doc["nodes"]["s2"] = {"account": "A", "parent": "ra", "article": "standort",
                          "status": "handed_over", "title": "Standort DE02",
                          "data": {"kennung": "DE02", "name": "Bonn"}}
    doc["nodes"]["g1"] = {"account": "A", "parent": "s1", "article": "gebaeude",
                          "status": "handed_over", "title": "Gebäude A", "data": {"name": "A"}}
    doc["nodes"]["c1"] = {"account": "A", "parent": "ra", "article": "ansprechpartner",
                          "status": "in_work", "title": "Erika", "data": {}, "contact": True}
    return doc


doc = fresh()
prov = st.Who("chef", "", {"admin"})
admin = st.Who("erika", "u1", {"partner"}, "A", "c1", [("ra", "account_admin")])
resp = st.Who("max", "u2", {"partner"}, "A", "c2", [("s1", "responsible")])
other = st.Who("eva", "u3", {"partner"}, "B", "c3", [("rb", "account_admin")])

print("=== Rechte und Sicht ===")
ok("Dienstleister sieht die Wurzel jedes Kontos", st.visible_roots(doc, prov, "B") == ["rb"])
ok("Kontoverwaltung sieht ihr Konto", st.visible_roots(doc, admin, "A") == ["ra"])
ok("Verantwortlicher sieht nur seinen Standort", st.visible_roots(doc, resp, "A") == ["s1"])
ok("Ansprechpartner von B sieht in A nichts", st.visible_roots(doc, other, "A") == [])
ok("Rechte werden den Baum hinunter geerbt", "order" in st.rights_at(doc, resp, "g1"))
ok("Verantwortlicher hat am Nachbarstandort keine Rechte", st.rights_at(doc, resp, "s2") == set())
ok("Verantwortlicher darf keine Ansprechpartner anlegen",
   "manage_contacts" not in st.rights_at(doc, resp, "s1"))
ok("fremdes Konto: keine Rechte, auch mit Zuständigkeit am eigenen", st.rights_at(doc, other, "s1") == set())
ok("RFC-0145 D16: nur die Kontoverwaltung legt eine Freigabe an",
   st.is_account_admin(doc, admin, "A") and not st.is_account_admin(doc, resp, "A")
   and not st.is_account_admin(doc, prov, "A") and not st.is_account_admin(doc, admin, "B")
   and not st.is_account_admin(doc, other, "A"))

print("\n=== Was unter einem Kontext bestellbar ist ===")
empty = {"number": "", "positions": []}
ok("Gebäude unter Standort: ja", st.why_not(doc, resp, empty, "s1", SPECS["gebaeude"]) == "")
ok("Gebäude unter dem Konto: nein (Artikelregel)",
   st.why_not(doc, admin, empty, "ra", SPECS["gebaeude"]) == "nicht unter diesem Knoten bestellbar")
ok("Raum unter Gebäude: nein, erst eine Etage",
   st.why_not(doc, admin, empty, "g1", SPECS["raum"]) != "")
ok("Verantwortlicher am Nachbarstandort: nicht zuständig",
   "nicht zuständig" in st.why_not(doc, resp, empty, "s2", SPECS["gebaeude"]))
ok("Verantwortlicher: Ansprechpartner nicht", "Kontoverwaltung" in
   st.why_not(doc, resp, empty, "s1", SPECS["ansprechpartner"]))
ok("Kontoverwaltung: Ansprechpartner unter Standort ja",
   st.why_not(doc, admin, empty, "s1", SPECS["ansprechpartner"]) == "")
doc["nodes"]["s3"] = {"account": "A", "parent": "ra", "article": "standort", "status": "ordered",
                      "title": "Standort DE03", "data": {"kennung": "DE03"}}
ok("ein Knoten vor „übergeben“ ist kein Kontext über Warenkörbe hinweg (D11)",
   "noch nicht nutzbar" in st.why_not(doc, admin, empty, "s3", SPECS["gebaeude"]))
del doc["nodes"]["s3"]

print("\n=== Warenkorb ===")
p1 = st.add_position(doc, admin, "A", "ra", SPECS["standort"],
                     st.form_data(SPECS["standort"], {"f_kennung": "DE09", "f_name": "Aachen"}))
ok("Position hat ihre Kennung ab dem ersten Klick (D9)", p1["pos"] == "0010"
   and st.cart_of(doc, admin, "A")["number"] == "W-000001")
p2 = st.add_position(doc, admin, "A", "pos:0010", SPECS["gebaeude"],
                     st.form_data(SPECS["gebaeude"], {"f_name": "Halle 1"}))
ok("Position unter einer Position desselben Warenkorbs (D11)", p2["parent"] == "pos:0010")
p3 = st.add_position(doc, admin, "A", "pos:0020", SPECS["etage"],
                     st.form_data(SPECS["etage"], {"f_name": "EG"}))
ok("drei Ebenen im Warenkorb", p3["pos"] == "0030")
try:
    st.form_data(SPECS["standort"], {"f_name": "ohne Kennung"})
    ok("Pflichtfeld fehlt: abgewiesen", False)
except st.Refused as e:
    ok("Pflichtfeld fehlt: abgewiesen mit Feldname", "Standortkennung" in str(e), str(e))
try:
    st.form_data(SPECS["ansprechpartner"], {"f_name": "X", "f_email": "kein-at", "f_rolle": "responsible"})
    ok("E-Mail ohne @: abgewiesen", False)
except st.Refused:
    ok("E-Mail ohne @: abgewiesen", True)
try:
    st.form_data(SPECS["ansprechpartner"], {"f_name": "X", "f_email": "x@y.de", "f_rolle": "chef"})
    ok("Rolle außerhalb der Auswahl: abgewiesen", False)
except st.Refused:
    ok("Rolle außerhalb der Auswahl: abgewiesen", True)
ok("ein Warenkorb je Person und Konto (D6): Max hat einen eigenen",
   st.cart_of(doc, resp, "A")["positions"] == [])
c = st.cart_of(doc, admin, "A")
gone = st.remove_position(json.loads(json.dumps(c)), "0020")
ok("Entfernen nimmt die Positionen darunter mit", gone == {"0020", "0030"})

print("\n=== Übernehmen: Prüfungen (§7.1) ===")
ok("ein guter Warenkorb hat keine Probleme", st.check_cart(doc, admin, "A", c, SPECS) == [])
c_dup = json.loads(json.dumps(c))
c_dup["positions"][0]["data"]["kennung"] = "DE01"
probs = st.check_cart(doc, admin, "A", c_dup, SPECS)
ok("Standortkennung, die es im Konto schon gibt: Problem an Position 0010",
   probs and probs[0][0] == "0010" and "DE01" in probs[0][1], probs)
doc["nodes"]["sb"] = {"account": "B", "parent": "rb", "article": "standort",
                      "status": "handed_over", "title": "B-Standort", "data": {"kennung": "DE09"}}
ok("dieselbe Kennung in einem ANDEREN Konto stört nicht (§10 Nr. 2: nichts verraten)",
   st.check_cart(doc, admin, "A", c, SPECS) == [])
specs2 = json.loads(json.dumps(SPECS))
specs2["gebaeude"]["version"] = 2
probs = st.check_cart(doc, admin, "A", c, specs2)
ok("neue Artikelversion seit dem Warenkorb: Problem an der Position",
   probs and probs[0][0] == "0020" and "Version 2" in probs[0][1], probs)
del specs2["etage"]
ok("zurückgezogener Artikel: Problem", any(p == "0030" for p, _ in st.check_cart(doc, admin, "A", c, specs2)))

print("\n=== Übernehmen: das Sammelschreiben (§7.2) ===")
ops = st.batch_ops(doc, "A", c, SPECS, lambda o: "urn:oaap:obj:" + o)
ups = [o for o in ops if o["op"] == "upsert"]
ok("je Position ein Upsert unter der Positionskennung",
   [o["key"] for o in ups] == ["A/W-000001/0010", "A/W-000001/0020", "A/W-000001/0030"])
ok("der Standort hängt am Konto (Kennung), das Gebäude am Standort (Schlüssel im Sammelschreiben)",
   ups[0]["groups"]["bestand.node"]["relations"][0]["target"] == "urn:oaap:obj:ra"
   and ups[1]["groups"]["bestand.node"]["relations"][0]["target_key"] == "A/W-000001/0010")
ok("Status erst nach allen Upserts: ordered, dann handed_over",
   [o["to"] for o in ops if o["op"] == "status"][:2] == ["ordered", "handed_over"]
   and ops.index(next(o for o in ops if o["op"] == "status")) == 3)
cart_c = {"number": "W-000002", "positions": [
    {"pos": "0010", "article": "ansprechpartner", "version": 1, "parent": "s1",
     "data": {"name": "Max", "email": "max@kunde.example", "rolle": "responsible"}, "title": "Max"}]}
cops = st.batch_ops(doc, "A", cart_c, SPECS, lambda o: "urn:oaap:obj:" + o)
g = cops[0]["groups"]
ok("Ansprechpartner: Zuständigkeit mit Rolle als Annotation (D24)",
   g["bestand.contact"]["relations"][0] == {"key": "stockResponsibleFor", "target": "urn:oaap:obj:s1",
                                            "annotations": {"stockRole": "responsible"}},
   g["bestand.contact"]["relations"])
ok("die E-Mail steht nur in der persönlichen Gruppe, nicht in den Angaben",
   "max@" not in g["bestand.node"]["attributes"]["stockData"]
   and g["bestand.contact"]["attributes"]["stockEmail"] == "max@kunde.example")
ok("Ansprechpartner wartet auf die Bestätigung: in_work",
   [o["to"] for o in cops if o["op"] == "status"] == ["ordered", "in_work"])

results = [{"op": "upsert", "id": "urn:oaap:obj:n" + str(i)} for i in range(3)] + [{"op": "status"}] * 6
order, by_pos = st.apply_result(doc, admin, "A", c, SPECS, results, "2026-12-06 12:00")
ok("nach dem Übernehmen: Knoten im eigenen Speicher, Eltern aufgelöst",
   doc["nodes"]["n1"]["parent"] == "n0" and doc["nodes"]["n2"]["parent"] == "n1"
   and doc["nodes"]["n0"]["parent"] == "ra")
ok("der Warenkorb ist weg, der Auftrag bleibt", st.cart_of(doc, admin, "A")["positions"] == []
   and doc["orders"]["A"][0]["number"] == "W-000001")
p = st.add_position(doc, admin, "A", "ra", SPECS["standort"], {"kennung": "DE10", "name": "x"})
ok("der nächste Warenkorb hat eine neue Nummer (D16, je Konto)",
   st.cart_of(doc, admin, "A")["number"] == "W-000002")
ok("der neue Standort ist sofort Kontext (Datenartikel: übergeben)",
   st.why_not(doc, admin, {"number": "", "positions": []}, "n0", SPECS["gebaeude"]) == "")

print("\n=== Stufe 2: Angebot (§6) ===")
import datetime  # noqa: E402
today = datetime.date(2026, 12, 7)
doc = fresh()
doc["nodes"]["r1"] = {"account": "A", "parent": "g1", "article": "raum", "status": "handed_over",
                      "title": "Raum 1", "data": {}}
cart = {"number": "W-000005", "positions": [
    {"pos": "0010", "article": "arbeitsplatz", "version": 1, "parent": "r1",
     "data": {"bezeichnung": "AP 1"}, "title": "Arbeitsplatz AP 1"},
    {"pos": "0020", "article": "einrichtung", "version": 1, "parent": "pos:0010",
     "data": {"wunschtermin": "2026-12-20"}, "title": "Arbeitsplatz einrichten"},
    {"pos": "0030", "article": "arbeitsplatz", "version": 1, "parent": "r1",
     "data": {"bezeichnung": "AP 2"}, "title": "Arbeitsplatz AP 2"}]}
ok("Prüfung: Leistung unter einem Arbeitsplatz im selben Warenkorb",
   st.check_cart(doc, admin, "A", cart, SPECS) == [], st.check_cart(doc, admin, "A", cart, SPECS))
pl = st.plan(doc, cart, SPECS)
ok("Plan: Datenobjekte übergeben, die Leistung wartet auf ein Angebot",
   pl == {"0010": "handed_over", "0020": "configured", "0030": "handed_over"}, pl)
ops = st.batch_ops(doc, "A", cart, SPECS, lambda o: "urn:oaap:obj:" + o)
ok("die Leistung bekommt keine Statusoperation (bleibt configured)",
   not any(o["op"] == "status" and o["key"].endswith("/0020") for o in ops))
results = [{"op": "upsert", "id": "urn:oaap:obj:" + x} for x in ("ap1", "ein", "ap2")]
order, _ = st.apply_result(doc, admin, "A", cart, SPECS, results, "2026-12-07 10:00")
ok("der Auftrag trägt ein offenes Angebot über Position 0020",
   order["quote"] == {"state": "open", "positions": ["0020"], "lines": {}})
ok("Kunde kann kein Angebot abgeben",
   _raises(lambda: st.issue_quote(doc, admin, "A", "W-000005", {}, 14, today)))
ok("Angebot ohne Preis: abgewiesen",
   _raises(lambda: st.issue_quote(doc, prov, "A", "W-000005", {"0020": {}}, 14, today)))
ch = st.issue_quote(doc, prov, "A", "W-000005", {"0020": {"price": "180,50", "date": "2026-12-22"}}, 14, today)
ok("Angebot abgegeben: Leistung offered, Termin geplant, gültig 14 Tage",
   ch == [("ein", "offered")] and doc["nodes"]["ein"]["planned_for"] == "2026-12-22"
   and order["quote"]["valid_until"] == "2026-12-21" and order["quote"]["total"] == "180.50")
ok("ein Verantwortlicher eines anderen Auftrags entscheidet nicht",
   not st.can_decide(doc, resp, "A", order) and not st.can_decide(doc, prov, "A", order))
ok("abgelaufen: Annehmen abgewiesen",
   _raises(lambda: st.decide_quote(doc, admin, "A", "W-000005", True, datetime.date(2026, 12, 22))))
ch = st.decide_quote(doc, admin, "A", "W-000005", True, today)
ok("angenommen: Leistung beauftragt", ch == [("ein", "ordered")] and order["quote"]["state"] == "accepted")
due = st.due_bundles(doc, "A")
ok("fällig: ein Bündel je Auftrag und Team", due == {("W-000005", "service"): ["ein"]}, due)
b = st.make_bundle(doc, "A", "W-000005", "service", due[("W-000005", "service")], "2026-12-07 10:05")
ok("Bündel B-000001, Knoten kennt sein Bündel", b["number"] == "B-000001"
   and doc["nodes"]["ein"]["bundle"] == "B-000001" and st.due_bundles(doc, "A") == {})

print("\n=== Stufe 2: Rückmeldung des Vorgangs (D15) ===")
ev = {"id": "e1", "type": "app.vorgaenge.case.statuschanged.v1",
      "data": {"case": "V-2026-0100", "from": "new", "to": "in_progress",
               "object": {"kind": "bundle", "id": "A/B-000001"}}}
ok("Bündel ohne Vorgang: Ereignis wird nicht angenommen", st.case_event(doc, ev) is None)
b["case"], b["state"] = "V-2026-0100", "sent"
ev["id"] = "e2"
r = st.case_event(doc, ev)
ok("in Arbeit: Leistung in_work", r and r[1] == [("ein", "in_work")] and b["state"] == "in_work")
ok("dasselbe Ereignis zweimal: nichts", st.case_event(doc, ev) is None)
fake = dict(ev, id="e3", data=dict(ev["data"], case="V-2026-0999", to="closed"))
ok("ein fremder Vorgang meldet nichts für dieses Bündel (§10 Nr. 7)", st.case_event(doc, fake) is None
   and doc["nodes"]["ein"]["status"] == "in_work")
done = dict(ev, id="e4", data=dict(ev["data"], to="closed"))
r = st.case_event(doc, done)
ok("geschlossen: Leistung übergeben, Bündel erledigt", r and ("ein", "handed_over") in r[1]
   and b["state"] == "done")

n_log = len(doc["log"]["A"])
r = st.case_event(doc, dict(done, id="e5", data=dict(done["data"], to="answered")))
ok("schon erledigt: keine Änderung, kein zweiter Protokolleintrag",
   r is not None and r[1] == [] and len(doc["log"]["A"]) == n_log)

print("\n=== Stufe 2: Sperren und Storno (§5.4) ===")
st.set_lock(doc, resp, "A", "s1", True, "x")
ok("gesperrter Standort: darunter wird nichts bestellt",
   "Gesperrt" in st.why_not(doc, resp, empty, "g1", SPECS["etage"]))
ok("der Nachbarstandort bleibt offen", st.why_not(doc, admin, empty, "s2", SPECS["gebaeude"]) == "")
ok("Max sperrt das Konto nicht", _raises(lambda: st.set_lock(doc, resp, "A", "ra", True, "x")))
st.set_lock(doc, resp, "A", "s1", False, "x")
ok("entsperrt: wieder bestellbar", st.why_not(doc, resp, empty, "g1", SPECS["etage"]) == "")
doc["nodes"]["q1"] = {"account": "A", "parent": "s1", "article": "gebaeude", "status": "configured",
                      "title": "Gebäude Q", "data": {}}
doc["nodes"]["q2"] = {"account": "A", "parent": "q1", "article": "etage", "status": "configured",
                      "title": "Etage Q", "data": {}}
ch, _t = st.cancel(doc, resp, "A", "q1", "", "x")
ok("bis angeboten: Storno sofort, mit allem darunter", sorted(ch) == [("q1", "cancelled"), ("q2", "cancelled")])
doc["nodes"]["o1"] = {"account": "A", "parent": "s1", "article": "gebaeude", "status": "ordered",
                      "title": "Gebäude O", "data": {}}
ch, _t = st.cancel(doc, resp, "A", "o1", "doch nicht", "x")
ok("ab beauftragt: eine Bitte, kein Storno", ch == [] and doc["nodes"]["o1"]["cancel_request"]["reason"] == "doch nicht")
ok("der Kunde entscheidet seine Bitte nicht selbst",
   _raises(lambda: st.decide_cancel(doc, admin, "A", "o1", True, "x")))
ch = st.decide_cancel(doc, prov, "A", "o1", True, "x")
ok("der Dienstleister nimmt die Bitte an: storniert", ch == [("o1", "cancelled")])
ok("Übergebenes wird nicht storniert", _raises(lambda: st.cancel(doc, admin, "A", "s2", "", "x")))
ok("Protokoll: jede Handlung mit wer und wann", len(doc["log"]["A"]) >= 8
   and all({"at", "by", "what"} <= set(x) for x in doc["log"]["A"]))

print(f"\n{'OK' if not fails else 'FEHLER'}: {fails} Fehlschläge")
sys.exit(1 if fails else 0)
